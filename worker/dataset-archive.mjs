import { status } from './storage.mjs';

export const ARCHIVE_CRONS = ['47 * * * *','57 * * * *'];
const KEEP = 8;
const SIZE_BUDGET = 8_000_000_000;
const MIN_AGE = 48 * 60 * 60 * 1000;
const LIMIT = 8;
const D1_WARNING_BYTES = 300_000_000;
const encoder = new TextEncoder();
const hashBytes = async bytes => Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)),
 byte => byte.toString(16).padStart(2, '0')).join('');

async function transform(bytes,stream){
 return new Uint8Array(await new Response(new Blob([bytes]).stream().pipeThrough(stream)).arrayBuffer());
}

const candidates = `WITH ranked AS (
 SELECT v.name,v.hash,v.fetched_at,ROW_NUMBER() OVER (
  PARTITION BY v.name ORDER BY v.fetched_at DESC,v.hash DESC
 ) AS pos
 FROM dataset_versions v
)
SELECT r.name,r.hash,r.fetched_at,
 a.bytes AS archived_bytes
FROM ranked r
LEFT JOIN dataset_current c ON c.name=r.name AND c.hash=r.hash
LEFT JOIN dataset_archive_receipts a ON a.name=r.name AND a.hash=r.hash AND a.fetched_at=r.fetched_at
WHERE r.pos>? AND r.fetched_at<? AND c.hash IS NULL AND (?=1 OR a.hash IS NULL)
ORDER BY r.fetched_at,r.name,r.hash LIMIT ?`;

export async function archiveSuperseded(db,bucket,{now=Date.now(),prune=false,limit=LIMIT}={}){
 if(!db||!bucket)throw Error('Archive DB and private bucket are required');
 if(!Number.isInteger(limit)||limit<1||limit>LIMIT)throw Error('Invalid archive batch size');
 const cutoff=new Date(now-MIN_AGE).toISOString();
 const token=crypto.randomUUID();
 const lease=await db.prepare(`INSERT INTO leases(name,token,expires) VALUES('dataset-archive',?,?)
 ON CONFLICT(name) DO UPDATE SET token=excluded.token,expires=excluded.expires WHERE leases.expires<?`)
 .bind(token,now+15*60*1000,now).run();
 if(!lease.meta.changes)return {skipped:'archive_already_running'};
 try{
  const sum=await db.prepare('SELECT COALESCE(SUM(bytes),0) AS bytes FROM dataset_archive_receipts').first();
  let bytes=Number(sum.bytes), verified=0, pruned=0, paused=false;
  const {results}=await db.prepare(candidates).bind(KEEP,cutoff,+prune,limit).all();
  // Never publish the payload or bucket credentials. Only the private bucket gets a copy.
  for(const candidate of results){
   const {name,hash}=candidate;
   const row=await db.prepare('SELECT payload,source_through,fetched_at FROM dataset_versions WHERE name=? AND hash=?')
    .bind(name,hash).first();
   if(!row||row.fetched_at!==candidate.fetched_at)continue;
   const data=encoder.encode(row.payload);
   if(!/^[a-f0-9]{64}$/.test(hash)||await hashBytes(data)!==hash)throw Error('Archive source checksum mismatch');
   const key='talvoryn/dataset-versions/v1/'+encodeURIComponent(name)+'/'+hash+'/'+encodeURIComponent(row.fetched_at)+'.json.gz';
   const metadata={sha256:hash,sourceThrough:row.source_through??'',fetchedAt:row.fetched_at};
   let storedBytes=candidate.archived_bytes;
   if(storedBytes===null){
    const compressed=await transform(data,new CompressionStream('gzip'));
    storedBytes=compressed.byteLength;
    if(bytes+storedBytes>SIZE_BUDGET){paused=true;break;}
    await bucket.put(key,compressed,{sha256:await hashBytes(compressed),onlyIf:new Headers({'If-None-Match':'*'}),
     httpMetadata:{contentType:'application/json',contentEncoding:'gzip'},customMetadata:metadata});
   }
   const copy=await bucket.get(key);
   if(!copy||copy.size!==storedBytes||copy.customMetadata?.sha256!==hash
     ||copy.customMetadata?.fetchedAt!==row.fetched_at||copy.customMetadata?.sourceThrough!==metadata.sourceThrough)
     throw Error('Archive readback did not match');
   let restored;
   try{restored=await transform(await copy.arrayBuffer(),new DecompressionStream('gzip'));}
   catch{throw Error('Archive readback could not be decompressed');}
   if(await hashBytes(restored)!==hash)throw Error('Archive readback checksum did not match');
   const receipt=await db.prepare(`INSERT OR IGNORE INTO dataset_archive_receipts(name,hash,fetched_at,object_key,bytes,verified_at)
     VALUES(?,?,?,?,?,?)`).bind(name,hash,row.fetched_at,key,storedBytes,new Date(now).toISOString()).run();
   if(receipt.meta.changes)bytes+=storedBytes;
   verified++;
   if(!prune)continue;
   const deleted=await db.prepare(`DELETE FROM dataset_versions
    WHERE name=? AND hash=? AND fetched_at=? AND fetched_at<?
    AND NOT EXISTS (SELECT 1 FROM dataset_current c WHERE c.name=? AND c.hash=?)
    AND EXISTS (SELECT 1 FROM dataset_archive_receipts a WHERE a.name=? AND a.hash=? AND a.fetched_at=?)
    AND (SELECT COUNT(*) FROM dataset_versions newer WHERE newer.name=? AND (
     newer.fetched_at>? OR (newer.fetched_at=? AND newer.hash>?)
    ))>=?`).bind(name,hash,row.fetched_at,cutoff,name,hash,name,hash,row.fetched_at,
     name,row.fetched_at,row.fetched_at,hash,KEEP).run();
   pruned+=deleted.meta.changes;
  }
  const d1Bytes=Number.isFinite(lease.meta.size_after)?lease.meta.size_after:null;
  return {verified,pruned,archiveBytes:bytes,pausedAtArchiveBudget:paused,
   d1Bytes,d1StorageWarning:d1Bytes===null?null:d1Bytes>=D1_WARNING_BYTES};
 }finally{
  await db.prepare("DELETE FROM leases WHERE name='dataset-archive' AND token=?").bind(token).run();
 }
}

export async function runDatasetArchive(env,event){
 if(!env.DATASET_ARCHIVE||env.TALVORYN_ARCHIVE_MODE!=='copy'&&env.TALVORYN_ARCHIVE_MODE!=='prune')return {skipped:'archive_disabled'};
 const startedAt=new Date().toISOString();
 try{
  const result=await archiveSuperseded(env.DB,env.DATASET_ARCHIVE,{prune:env.TALVORYN_ARCHIVE_MODE==='prune'});
  if(!result.skipped)await status(env.DB,'dataset-archive',{...result,startedAt,lastSuccess:startedAt,cron:event.cron});
  return result;
 }catch(error){
  console.warn(JSON.stringify({event:'dataset_archive_failed',category:error?.name==='TypeError'?'binding_or_network':'verification_or_storage'}));
  await status(env.DB,'dataset-archive',{ok:false,startedAt,cron:event.cron,error:'Archive job failed safely; inspect Worker logs'});
  return {ok:false};
 }
}
