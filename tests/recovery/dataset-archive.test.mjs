import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {LocalD1} from './sqlite-d1.mjs';
import {archiveSuperseded,runDatasetArchive} from '../../worker/dataset-archive.mjs';
import {read,write} from '../../worker/storage.mjs';

const NOW=Date.parse('2026-12-03T14:00:00Z');
const oldDay=day=>new Date(NOW-(30-day)*86400000).toISOString();
function fixture(t) {
 const db=new LocalD1(':memory:');
 t.after(()=>db.close());
 for(const check of ['0001_ingestion','0002_dataset_archive'])db.sqlite.exec(readFileSync('migrations/'+check+'.sql','utf-8'));
 const items=new Map();
 const bucket={
  puts:0,
  async put(key,value,options) {
   this.puts++;
   assert.equal(options.onlyIf.get('if-none-match'),'*');
   assert.match(options.sha256,/^[a-f0-9]{64}$/);
   assert.equal(options.httpMetadata.contentEncoding,'gzip');
   if(items.has(key))return null;
   items.set(key,{size:value.byteLength,customMetadata:options.customMetadata,arrayBuffer:async()=>value});
   return {};
  },
  async get(key){return items.get(key)||null;}
 };
 return {db,bucket,items};
}
async function seed(db,count=12){
 const keys=[];
 for(let i=0;i<count;i++){
  const hash=await write(db,'fixture',{revision:i,note:"Unicode backup: ☂"},'sample');
  await db.prepare('UPDATE dataset_versions SET fetched_at=? WHERE name=? AND hash=?').bind(oldDay(i),'fixture',hash).run();
  keys.push(hash);
 }
 return keys;
}
const count=(db,name)=>db.sqlite.prepare('SELECT COUNT(*) AS n FROM '+name).get().n;
test('copy-only verifies older objects without deleting or rewriting current data',async t=>{
 const {db,bucket,items}=fixture(t); const hashes=await seed(db);
 const result=await archiveSuperseded(db,bucket,{now:NOW});
 assert.equal(result.verified,4);
 assert.equal(result.pruned,0);
 assert.equal(count(db,'dataset_versions'),12);
 assert.equal(count(db,'dataset_archive_receipts'),4);
 assert.equal(items.size,4);
 assert.equal((await read(db,'fixture')).revision,11);
 assert.equal((await archiveSuperseded(db,bucket,{now:NOW})).verified,0);
 assert.equal(bucket.puts,4);
 assert.equal(db.sqlite.prepare("SELECT hash FROM dataset_current WHERE name='fixture'").get().hash,hashes.at(-1));
});
test('prune leaves current and eight newest revisions intact',async t=>{
 const {db,bucket,items}=fixture(t);const hashes=await seed(db);
 const result=await archiveSuperseded(db,bucket,{now:NOW,prune:true});
 assert.equal(result.pruned,4);
 assert.equal(count(db,'dataset_versions'),8);
 assert.deepEqual(db.sqlite.prepare('SELECT hash FROM dataset_versions ORDER BY fetched_at').all().map(r=>r.hash),hashes.slice(4));
 assert.equal(items.size,4);
});
test('does not prune if private archive bytes differ, including an already existing copy',async t=>{
 const {db,bucket,items}=fixture(t);const [old]=await seed(db);
 await archiveSuperseded(db,bucket,{now:NOW});
 const item=[...items.values()].find(x=>x.customMetadata.sha256===old);
 item.arrayBuffer=async()=>new TextEncoder().encode('different archive bytes');
 await assert.rejects(archiveSuperseded(db,bucket,{now:NOW,prune:true}),/readback/);
 assert.equal(count(db,'dataset_versions'),12);
});
test('failed upload leaves D1 intact and releases the archive lease',async t=>{
 const {db,bucket}=fixture(t);await seed(db);
 bucket.put=async()=>{throw Error('offline')};
 await assert.rejects(archiveSuperseded(db,bucket,{now:NOW,prune:true}),/offline/);
 assert.equal(count(db,'dataset_versions'),12);
 assert.equal(count(db,'leases'),0);
 assert.equal(count(db,'dataset_archive_receipts'),0);
});
test('late switch to a candidate prevents its deletion',async t=>{
 const {db,bucket}=fixture(t);const [old]=await seed(db);
 const get=bucket.get.bind(bucket);
 bucket.get=async key=>{
  if(key.includes("/"+old+"/"))await db.prepare("UPDATE dataset_current SET hash=? WHERE name='fixture'").bind(old).run();
  return get(key);
 };
 const r=await archiveSuperseded(db,bucket,{now:NOW,prune:true});
 assert.equal(r.pruned,3);
 assert.equal((await read(db,'fixture')).revision,0);
 assert.equal(count(db,'dataset_versions'),9);
});
test('does not attempt storage when neither copy nor prune is enabled',async()=>{
 assert.deepEqual(await runDatasetArchive({DATASET_ARCHIVE:{}},{cron:'47 * * * *'}),{skipped:'archive_disabled'});
});
