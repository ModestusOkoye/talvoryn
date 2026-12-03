import {read,write,writeIfCurrent,currentRevision,status,health} from './storage.mjs';
import {collectWhaleHistory,diagnoseWhaleTransfer} from './whales.mjs';
import {beginWhaleDiscovery,advanceWhaleDiscoveryStored,whaleDiscoverySummary} from './whale-discovery-backfill.mjs';
import {openWhaleDiscoveryStore,saveWhaleDiscoveryInitial,commitWhaleDiscoveryPage,whaleDiscoveryCandidateSummary,listWhaleDiscoveryCandidates} from './whale-discovery-store.mjs';
import {EXCHANGE_REGISTRY} from './exchange-flows.mjs';
import {discoverCatalysts} from './catalyst-discovery.mjs';
import {reviewCatalyst} from './catalyst-review.mjs';
import {catalystImpact} from './catalyst-impact.mjs';
import {collectXCatalysts} from './catalyst-x.mjs';
const DAY=86400000,START='2026-04-01',iso=t=>new Date(t).toISOString().slice(0,10),finite=Number.isFinite;
const endpoints={volume:'https://api.llama.fi/summary/dexs/near-intents?excludeTotalDataChart=false&excludeTotalDataChartBreakdown=true',fees:'https://api.llama.fi/summary/fees/near-intents?dataType=dailyFees',revenue:'https://api.llama.fi/summary/fees/near-intents?dataType=dailyRevenue'};
const publicFiles=new Set(['performance','supply-history','supply-daily','research-models','near-raw','btc-raw','eth-raw','economic-catalysts','catalysts','catalyst-explanations','altcoin-total','integrators-data','supply-head']);
const reply=(data,code=200)=>new Response(JSON.stringify(data),{status:code,headers:{'Content-Type':'application/json','Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Access-Control-Allow-Origin':'*'}});
export function supplyImportErrorKind(error){
 const message=[error?.message,error?.cause?.message].filter(Boolean).join(' ');
 if(/SQLITE_FULL|database or disk is full|(?:storage|database).*(?:size|capacity).*limit/i.test(message))return 'd1_storage_limit';
 if(/daily row (?:read|write) limit/i.test(message))return 'd1_daily_limit';
 if(/overload|timeout|timed out/i.test(message))return 'd1_busy_or_timeout';
 if(/D1_ERROR|SQLITE|D1_EXEC_ERROR/i.test(message))return 'd1_error';
 return 'unexpected_import_error';
}
export async function json(url,body){const r=await fetch(url,{method:body?'POST':'GET',headers:{Accept:'application/json',...(body?{'Content-Type':'application/json'}:{})},body:body?JSON.stringify(body):undefined,redirect:'manual',signal:AbortSignal.timeout(20000)});if(!r.ok)throw Error('Upstream HTTP '+r.status+' at '+new URL(url).hostname);const d=await r.json();if(d.error)throw Error('Upstream returned an RPC error');return d}
export function dailySeries(d,now=Date.now()){if(!Array.isArray(d.totalDataChart))throw Error('Missing daily series');const out={},end=iso(now);for(const [t,v] of d.totalDataChart){const day=iso(Number(t)*1000);if(day<START||day>=end)continue;if(!finite(v)||v<0||Object.hasOwn(out,day))throw Error('Invalid or duplicate daily observation');out[day]=v}if(!Object.keys(out).length)throw Error('Empty daily series');return out}
async function activity(db){const prior=await read(db,'activity')||{},errors={};for(const [name,url] of Object.entries(endpoints)){try{const d=dailySeries(await json(url));prior[name]={daily:d,source:url,through:Object.keys(d).sort().at(-1),fetchedAt:new Date().toISOString()}}catch(e){errors[name]=e.message}}if(!Object.keys(prior).length)throw Error('No verified activity observations');await write(db,'activity',prior);return {through:Object.fromEntries(Object.entries(prior).map(([k,v])=>[k,v.through])),errors}}
async function markets(db){const errors={},through={};for(const [name,coin] of [['near','near'],['btc','bitcoin'],['eth','ethereum']]){try{const span=Math.floor((Date.now()-Date.parse(START))/DAY)+1,u=`https://coins.llama.fi/chart/coingecko:${coin}?start=${Date.parse(START)/1000}&span=${span}&period=1d`,d=await json(u),rows=d.coins?.['coingecko:'+coin]?.prices;if(!Array.isArray(rows)||!rows.length||rows.some(p=>!finite(p.price)||p.price<=0||!finite(p.timestamp)))throw Error('Invalid market data');through[name]=new Date(Math.max(...rows.map(p=>p.timestamp))*1000).toISOString();await write(db,name+'-raw',d,through[name])}catch(e){errors[name]=e.message}}return {through,errors}}
async function supplyHead(db){const d=await json('https://rpc.mainnet.near.org',{jsonrpc:'2.0',id:'talvoryn',method:'block',params:{finality:'final'}}),h=d.result?.header;if(!h||!/^\d+$/.test(h.total_supply)||!h.hash||!h.timestamp_nanosec)throw Error('Unverified final block');const observedAt=new Date(Number(BigInt(h.timestamp_nanosec)/1000000n)).toISOString();await write(db,'supply-head',{source:'https://rpc.mainnet.near.org',observedAt,checkedAt:new Date().toISOString(),block:h.hash,height:h.height,totalSupplyYocto:h.total_supply},observedAt);return {through:observedAt}}
// Resume bounded pages; never treat an unfinished pagination range as complete.
async function buybacks(db){const base=await read(db,'buybacks')||{daily:{},throughExclusive:START},pending=await read(db,'buybacks-pending')||{from:Math.max(Date.parse(START),Date.parse(base.throughExclusive)-DAY),to:Date.parse(iso(Date.now())),rows:[]};if(pending.to<=pending.from)return {through:base.throughExclusive};let complete=false;for(let page=0;page<4;page++){const d=await json('https://transfers.main.fastnear.com/v0/transfers',{account_id:'buybacks.multisignature.near',direction:'receiver',limit:100,desc:false,from_timestamp_ms:pending.from,to_timestamp_ms:pending.to,...(pending.cursor?{resume_token:pending.cursor}:{})});if(!Array.isArray(d.transfers))throw Error('Invalid transfer response');pending.rows.push(...d.transfers);if(!d.resume_token){complete=true;break}if(d.resume_token===pending.cursor)throw Error('Repeated transfer cursor');pending.cursor=d.resume_token}if(!complete){await write(db,'buybacks-pending',pending);return {through:base.throughExclusive,pending:true}}const seen=new Set(),sums={};for(const r of pending.rows){if(r.asset_type!=='Near')continue;if(r.account_id!=='buybacks.multisignature.near')throw Error('Wrong buyback recipient');const amount=BigInt(r.amount);if(amount<=0n)continue;const t=Number(BigInt(r.block_timestamp)/1000000n);if(t<pending.from||t>=pending.to)throw Error('Transfer outside requested interval');const id=r.receipt_id+':'+r.transfer_index;if(seen.has(id))continue;seen.add(id);const day=iso(t);sums[day]=(sums[day]||0n)+amount}for(let t=pending.from;t<pending.to;t+=DAY){const day=iso(t);base.daily[day]=Number(sums[day]||0n)/1e24}base.throughExclusive=iso(pending.to);base.checkedAt=new Date().toISOString();base.source='https://transfers.main.fastnear.com/v0/transfers';await write(db,'buybacks',base,base.throughExclusive);await db.batch([db.prepare("DELETE FROM dataset_current WHERE name='buybacks-pending'"),db.prepare("DELETE FROM dataset_versions WHERE name='buybacks-pending'")]);return {through:base.throughExclusive,transfers:seen.size}}
export function assemble(base,activity,prices,buy,supply,supplyHistory){if(!base||!activity||!['volume','fees','revenue'].every(k=>activity[k]?.daily))return base;const through=['volume','fees','revenue'].map(k=>activity[k].through).sort()[0],old=new Map(base.daily.map(r=>[r.date,r])),daily=[];for(let t=Date.parse(START);iso(t)<=through;t+=DAY){const date=iso(t),r={...old.get(date),date};
const supplyRow=supply?.daily?.find(x=>x.date===date);
if(supply){
r.mint=finite(supplyRow?.mint)?supplyRow.mint:(finite(r.mint)?r.mint:null);
r.burn=finite(supplyRow?.burn)?supplyRow.burn:(finite(r.burn)?r.burn:null);
}for(const k of ['volume','fees','revenue'])r[k]=activity[k].daily[date]??null;for(const [name,coin] of [['near','near'],['btc','bitcoin'],['eth','ethereum']]){const v=prices[name]?.coins?.['coingecko:'+coin]?.prices?.find(p=>Math.abs(p.timestamp-t/1000)<=900);r[name]=v?.price??r[name]??null}r.buy=buy&&date<buy.throughExclusive?buy.daily[date]??r.buy??null:r.buy??null;r.buyUsdEstimate=finite(r.buy)&&finite(r.near)?r.buy*r.near:null;daily.push(r)}const months=[];for(const month of [...new Set(daily.map(r=>r.date.slice(0,7)))]){const rows=daily.filter(r=>r.date.startsWith(month)),prior=base.months.find(r=>r.month===month),expected=new Date(Date.UTC(+month.slice(0,4),+month.slice(5),0)).getUTCDate(),sameEnd=prior?.through===rows.at(-1).date,r={...prior,month,days:rows.length,through:rows.at(-1).date,complete:rows.length===expected,coverage:{},notes:sameEnd?[...(prior?.notes||[])]:['Month in progress or supply coverage incomplete; missing values are not zero.'],growth:{}};for(const k of ['volume','fees','revenue','buy','buyUsdEstimate']){r.coverage[k]=rows.filter(x=>finite(x[k])).length;r[k]=r.coverage[k]===rows.length?rows.reduce((n,x)=>n+x[k],0):null}for(const k of ['mint','burn']){
r.coverage[k]=rows.filter(x=>finite(x[k])).length;
const history=supplyHistory?.months?.find(x=>x.month===month&&x.from===month+'-01'&&x.toExclusive===new Date(Date.UTC(+month.slice(0,4),+month.slice(5),1)).toISOString().slice(0,10));
r[k]=r.coverage[k]===rows.length?rows.reduce((n,x)=>n+x[k],0):r.complete&&finite(history?.[k])?history[k]:sameEnd&&finite(prior?.[k])?prior[k]:null;
}r.feeRate=r.volume>0&&finite(r.fees)?r.fees/r.volume:null;r.captureRate=r.fees>0&&finite(r.revenue)?r.revenue/r.fees:null;r.buyPriceEstimate=r.buy>0&&finite(r.buyUsdEstimate)?r.buyUsdEstimate/r.buy:null;const previous=months.at(-1);if(previous){const prev=daily.filter(x=>x.date.startsWith(previous.month)).slice(0,r.complete?undefined:r.days);for(const k of ['volume','fees','revenue','buy']){const p=prev.length&&(r.complete||prev.length===r.days)&&prev.every(x=>finite(x[k]))?prev.reduce((n,x)=>n+x[k],0):null;r.growth[k]=finite(r[k])&&p>0?r[k]/p-1:null}}months.push(r)}return {...base,daily,months,meta:{...base.meta,through,activitySourceStatus:activity,activityCheckedAt:new Date().toISOString(),definitions:base.meta.definitions}}}
async function publishPerformance(db){const base=await read(db,'performance'),a=await read(db,'activity'),p={};for(const k of ['near','btc','eth'])p[k]=await read(db,k+'-raw');const result=assemble(base,a,p,await read(db,'buybacks'),await read(db,'supply-daily'),await read(db,'supply-history'));if(result)await write(db,'performance',result,result.meta.through)}
export function shouldThrottleJob(last,name,cron,now){
 // The two whale schedules run ten minutes apart. A successful first
 // half must never throttle the second half of the same cohort.
 if(name==='whales'&&last?.cron!==cron)return false;
 return !!last?.lastSuccess&&now-Date.parse(last.lastSuccess)<3500000;
}
export async function runScheduled(env,event={scheduledTime:Date.now(),cron:'manual-test'}){if(!env.DB)throw Error('D1 DB binding is required');const db=env.DB,now=Date.now(),token=crypto.randomUUID(),lease=await db.prepare('INSERT INTO leases(name,token,expires) VALUES(?,?,?) ON CONFLICT(name) DO UPDATE SET token=excluded.token,expires=excluded.expires WHERE leases.expires<?').bind('ingestion',token,now+14*60000,now).run();if(!lease.meta.changes)return {skipped:'Another refresh holds the lease'};const results={},priorHealth=await health(db);try{let jobs=[['activity',activity],['markets',markets],['supply-head',supplyHead],['buybacks',buybacks],['integrators',async db=>{const d=await json('https://nearstats.org/api/integrators.json');if(!d.ready||!d.dataEndsAt||!['24h','7d','30d','all'].every(k=>d.windows?.[k]?.available&&Array.isArray(d.windows[k].rows)&&d.windows[k].rows.every(r=>finite(r.volumeUsd)&&r.volumeUsd>=0&&finite(r.swaps)&&r.swaps>=0)))throw Error('Invalid integrator windows');const out={ready:true,generatedAt:d.generatedAt,dataStartsAt:d.dataStartsAt,dataEndsAt:d.dataEndsAt,windows:d.windows,license:d.license,attribution:d.attribution};await write(db,'integrators-data',out,d.dataEndsAt);return {through:d.dataEndsAt}}]];jobs.push(['catalyst-discovery',async db=>{const prior=await read(db,'catalyst-discovery')||{};const data=await discoverCatalysts(prior,{githubToken:env.GITHUB_TOKEN});await write(db,'catalyst-discovery',data,data.lastCheckedAt);
 if(data.hackathon?.ok&&Number.isInteger(data.hackathon.total)){
  const feed=await read(db,'economic-catalysts');
  if(Array.isArray(feed?.items)){
   const original=feed.items.find(x=>x.id==='near-hackathon-2026');
   if(original){
    const count=data.hackathon.total,formatted=count.toLocaleString('en-US'),checkedAt=data.hackathon.checkedAt||data.lastCheckedAt;
    const item={...original,title:'NEAR Hackathon 2026 records '+formatted+' public project submissions',
     date:'2026-11-14',checkedAt:checkedAt.slice(0,10),status:'Official directory · publicly submitted projects',
     summary:'The official NEAR Hackathon directory lists '+formatted+' project submissions as of '+checkedAt+'. Submissions are not verified launched apps, users or distinct builders.',
     next:'Browse the official submission directory; watch which projects launch and show independently measurable adoption.',
     url:'https://nearhackathon.com/#projects',
     evidence:{total:count,checkedAt,definition:'Official public project submissions; not verified launches'},
     affects:['Ecosystem','Builders']};
    const nextFeed={...feed,items:feed.items.map(x=>x.id==='near-hackathon-2026'?item:x),updatedAt:checkedAt};
    await write(db,'economic-catalysts',nextFeed,checkedAt);
   }
  }
 }
 return {through:data.lastCheckedAt,candidateCount:data.pending.length,errors:Object.fromEntries(Object.entries(data.sources).filter(([_,v])=>!v.ok).map(([k,v])=>[k,v.error]))}}]);jobs.push(['catalyst-x',async db=>{
 const prior=await read(db,'catalyst-x')||{};
 const data=await collectXCatalysts(prior,env.X_BEARER_TOKEN);
 await write(db,'catalyst-x',{...data,pending:[]},data.lastCheckedAt);
 if(data.pending?.length){
  const discoveries=await read(db,'catalyst-discovery')||{pending:[],reviewedIds:[]};
  const known=new Map((discoveries.pending||[]).map(x=>[x.id,x]));
  const reviewed=new Set(discoveries.reviewedIds||[]);
  for(const finding of data.pending)if(!reviewed.has(finding.id)&&!known.has(finding.id))known.set(finding.id,finding);
  await write(db,'catalyst-discovery',{...discoveries,pending:[...known.values()].sort((a,b)=>String(b.observedAt).localeCompare(String(a.observedAt))).slice(0,180)},discoveries.lastCheckedAt||null);
 }
 return {through:data.lastCheckedAt,requestedPosts:data.budget?.reservedReads||0,candidateCount:data.pending?.length||0,errors:data.source?.ok?{}:{x:data.source?.error||'Unavailable'}};
}]);
if(['17 */3 * * *','27 */3 * * *'].includes(event.cron))jobs=[['whales',async db=>{const prior=await read(db,'whales');if(!prior?.roster?.length)throw Error('Verified whale roster has not been imported');const d=await collectWhaleHistory(prior,env.FASTNEAR_API_KEY,{batchIndex:event.cron==='27 */3 * * *'?1:0,batchCount:2,externalLimit:46});if(!d.ok&&!d.sourceRateLimited)throw Error('Wallet source incomplete');await write(db,'whales',d,d.through);return {through:d.through,checkedAt:d.checkedAt||null,pending:!!d.sourceRateLimited||Object.keys(d.pendingHistory||{}).length>0||!d.periods?.D?.complete,sourceRateLimited:!!d.sourceRateLimited,backupWallets:d.backupWallets||0,transferRequests:d.transferRequests||0,externalRequests:d.externalRequests||0,batchIndex:d.batchIndex??null,batchCount:d.batchCount??null,freshWallets:(d.wallets||[]).filter(w=>w.observedThrough&&d.checkedAt&&Math.abs(Date.parse(w.observedThrough)-Date.parse(d.checkedAt))<180000).length,pendingWallets:Object.keys(d.pendingHistory||{}).length,pendingReasons:Object.values(d.pendingHistory||{}).reduce((counts,w)=>{const reason=w.reason||'unknown';counts[reason]=(counts[reason]||0)+1;return counts},{}),coveredWallets:(d.periods?.D?.wallets||[]).length,totalWallets:(d.roster||[]).length,partialWallets:d.periods?.D?.partialWallets??null}}]];for(const [name,job]of jobs){const startedAt=new Date().toISOString();try{const last=priorHealth.find(r=>r.name===name);if(shouldThrottleJob(last,name,event.cron,now)){results[name]={skipped:'Already refreshed within this hour'};continue}const r=await job(db);results[name]=r;await status(db,name,{startedAt,...r,ok:!r.pending&&!Object.keys(r.errors||{}).length,lastSuccess:!r.pending&&!Object.keys(r.errors||{}).length?new Date().toISOString():last?.lastSuccess??null,cron:event.cron,scheduledTime:event.scheduledTime})}catch(e){results[name]={ok:false,error:e.message};const last=priorHealth.find(r=>r.name===name);await status(db,name,{...last,ok:false,attemptedAt:startedAt,error:e.message,cron:event.cron,scheduledTime:event.scheduledTime})}}await publishPerformance(db);return results}finally{await db.prepare('DELETE FROM leases WHERE name=? AND token=?').bind('ingestion',token).run()}}
export default {async scheduled(event,env){return runScheduled(env,event)},async fetch(req,env){try{const u=new URL(req.url),name=u.pathname.split('/').at(-1).replace(/\.json$/,'');if(!env.DB)return reply({error:'Durable storage is not connected'},503);if(u.pathname==='/api/health'){const jobs=await health(env.DB);return reply({storage:'D1',jobs:jobs.map(j=>({...j,stale:!j.lastSuccess||Date.now()-Date.parse(j.lastSuccess)>(j.name==='whales'?4:2)*3600000||Object.values(typeof j.through==='object'?j.through||{}:{value:j.through}).some(t=>!t||Date.now()-Date.parse(t)>(j.name==='whales'?4:j.name==='supply-head'?2:48)*3600000)})),scheduler:'See job scheduledTime and cron; configuration alone does not prove execution'})}if(req.method==='GET'&&u.pathname==='/api/catalysts'){
 const feed=await read(env.DB,'economic-catalysts');
 if(!feed)return reply({error:'Verified Catalyst dataset unavailable'},503);
 const performance=await read(env.DB,'performance');
 const items=(Array.isArray(feed.items)?feed.items:[]).map(item=>{
   const impact=catalystImpact(item,performance);
   return impact?{...item,impact}:item;
 });
 return reply({...feed,items});
}
if(req.method==='GET'&&u.pathname==='/api/catalysts/projects'){
 const page=Number(u.searchParams.get('page')||'1');
 if(!Number.isInteger(page)||page<1||page>500)return reply({error:'Page must be 1–500'},400);
 try{
  const d=await json('https://nearhackathon.com/api/projects?page='+page);
  if(d.preview||!Array.isArray(d.projects)||!Number.isInteger(d.total)||d.total<0||d.projects.length>50)throw Error('Unverified directory');
  return reply({page,total:d.total,pageSize:d.pageSize,projects:d.projects.map(p=>({
   id:String(p.id||''),project_name:String(p.project_name||'').slice(0,180),
   tracks:Array.isArray(p.tracks)?p.tracks.filter(x=>typeof x==='string').slice(0,5):[],
   demo_url:typeof p.demo_url==='string'&&p.demo_url.startsWith('https://x.com/')?p.demo_url:null
  })),source:'https://nearhackathon.com/#projects',definition:'Public submissions, not verified launches'});
 }catch{return reply({error:'Official hackathon directory temporarily unavailable'},503)}
}
if(req.method==='GET'&&u.pathname==='/api/catalysts/hackathon'){
 const d=await read(env.DB,'catalyst-discovery');
 const event=d?.hackathon;
 return event?.ok&&Number.isInteger(event.total)
  ?reply({total:event.total,checkedAt:event.checkedAt,source:event.url,definition:event.definition})
  :reply({available:false,checkedAt:d?.lastCheckedAt||null,source:'https://nearhackathon.com/#projects',error:d?.sources?.hackathon?.error||'Directory count not verified'},503);
}
if(req.method==='GET'&&u.pathname==='/api/catalysts/source-health'){
 const d=await read(env.DB,'catalyst-discovery');
 const x=await read(env.DB,'catalyst-x');
 return d?reply({checkedAt:d.lastCheckedAt,sources:{...d.sources,x:x?.source||{ok:false,code:'not_connected'}},xBudget:x?.budget||{day:null,reservedReads:0},pendingCount:d.pending?.length||0}):reply({available:false},503);
}
if(u.pathname==='/api/admin/catalyst-candidates'){
 if(!env.OWNER_API_TOKEN||req.headers.get('Authorization')!=='Bearer '+env.OWNER_API_TOKEN)return reply({error:'Unauthorized'},401);
 if(req.method!=='GET')return reply({error:'Use GET'},405);
 const data=await read(env.DB,'catalyst-discovery');
 return reply(data||{pending:[],lastCheckedAt:null,sources:{}});
}
if(u.pathname==='/api/admin/revision/supply-daily'){
  if(!env.OWNER_API_TOKEN||req.headers.get('Authorization')!=='Bearer '+env.OWNER_API_TOKEN)return reply({error:'Unauthorized'},401);
  if(req.method!=='GET')return reply({error:'Use GET'},405);
  return reply({hash:await currentRevision(env.DB,'supply-daily')});
}
if(req.method==='GET'&&u.pathname==='/data/source-status.json')return reply({mode:'dynamic',jobs:await health(env.DB),monthlySupply:(await read(env.DB,'supply-history'))?.meta,finalSupplyObservation:await read(env.DB,'supply-head')});if(req.method==='GET'&&(publicFiles.has(name)||u.pathname==='/api/whales'||u.pathname==='/api/catalysts')){const key=u.pathname==='/api/whales'?'whales':u.pathname==='/api/catalysts'?'economic-catalysts':name,d=await read(env.DB,key);return d?reply(d):reply({error:'Verified dataset unavailable',dataset:key},503)}if(req.method==='POST'&&u.pathname.replace(/\/$/,'')==='/api/admin/diagnose-whale-transfer'){if(!env.OWNER_API_TOKEN||req.headers.get('Authorization')!=='Bearer '+env.OWNER_API_TOKEN)return reply({error:'Unauthorized'},401);const prior=await read(env.DB,'whales');return reply({diagnosticVersion:2,...await diagnoseWhaleTransfer(prior,env.FASTNEAR_API_KEY)});}
if(u.pathname.startsWith('/api/admin/')){if(!env.OWNER_API_TOKEN||req.headers.get('Authorization')!=='Bearer '+env.OWNER_API_TOKEN)return reply({error:'Unauthorized'},401);if(req.method!=='POST')return reply({error:'Use POST'},405);if(u.pathname==='/api/admin/whale-discovery-backfill'){
 const mode=u.searchParams.get('mode')||'status';
 if(!['status','advance','candidates'].includes(mode))return reply({error:'Unknown discovery mode'},400);
 if(mode==='advance'&&!env.FASTNEAR_API_KEY)return reply({error:'FastNEAR key unavailable'},503);
 // Separate owner-only lease protects migration and page checkpoint state.
 const leaseToken=crypto.randomUUID(),clock=Date.now();
 const lease=await env.DB.prepare('INSERT INTO leases(name,token,expires) VALUES(?,?,?) ON CONFLICT(name) DO UPDATE SET token=excluded.token,expires=excluded.expires WHERE leases.expires<?')
  .bind('whale-discovery',leaseToken,clock+120000,clock).run();
 if(!lease.meta.changes)return reply({error:'Discovery already running'},409);
 try {
  let state=await openWhaleDiscoveryStore(env.DB);
  if(mode==='status')return reply({...whaleDiscoverySummary(state),...await whaleDiscoveryCandidateSummary(env.DB,state)});
  if(mode==='candidates')return reply({summary:{...whaleDiscoverySummary(state),...await whaleDiscoveryCandidateSummary(env.DB,state)},candidates:await listWhaleDiscoveryCandidates(env.DB,100)});
  if(!state){const whales=await read(env.DB,'whales');if(!whales?.roster)throw Error('Whale cohort missing');const initial=beginWhaleDiscovery(whales.roster,EXCHANGE_REGISTRY);const {candidates,...rest}=initial;state={...rest,revision:2,storage:'D1_rows'};await saveWhaleDiscoveryInitial(env.DB,state);}
  const knownAccounts=[...EXCHANGE_REGISTRY.cex,...EXCHANGE_REGISTRY.dex].map(x=>x.account);
  const fetchPage=async body=>{
   const r=await fetch('https://transfers.main.fastnear.com/v0/transfers',{method:'POST',
    headers:{Accept:'application/json','Content-Type':'application/json',Authorization:'Bearer '+env.FASTNEAR_API_KEY},
    body:JSON.stringify(body),signal:AbortSignal.timeout(10000)});
   if(!r.ok)throw Error('Source HTTP '+r.status);
   return r.json();
  };
  const next=await advanceWhaleDiscoveryStored(state,{fetchPage,knownAccounts,pageLimit:20,
   commitPage:(checkpoint,transfers,wallet,known)=>commitWhaleDiscoveryPage(env.DB,checkpoint,transfers,wallet,known)});
  const {requestsThisRun,...persisted}=next;
  return reply({...whaleDiscoverySummary(persisted),...await whaleDiscoveryCandidateSummary(env.DB,persisted),requestsThisRun});
 }finally{await env.DB.prepare('DELETE FROM leases WHERE name=? AND token=?').bind('whale-discovery',leaseToken).run();}
}
if(u.pathname==='/api/admin/catalyst-review'){
 const raw=await req.text();if(raw.length>9000)return reply({error:'Review input too large'},413);
 let input;try{input=JSON.parse(raw)}catch{return reply({error:'Invalid review JSON'},400)}
 const discovered=await read(env.DB,'catalyst-discovery');
 const candidate=discovered?.pending?.find(x=>x.id===input.id);
 let decision;try{decision=reviewCatalyst(candidate,input)}catch(e){return reply({error:e.message},400)}
 if(decision.decision==='approve'){
   const prior=await read(env.DB,'economic-catalysts')||{items:[]};
   const items=Array.isArray(prior.items)?prior.items:[];
   const index=items.findIndex(x=>x.id===decision.id);
   if(index===-1)items.unshift(decision.record);else items[index]=decision.record;
   await write(env.DB,'economic-catalysts',{...prior,items,reviewedAt:decision.reviewedAt.slice(0,10),updatedAt:decision.reviewedAt});
 }
 const reviewedIds=[...new Set([...(discovered.reviewedIds||[]),decision.id])].slice(-500);
 await write(env.DB,'catalyst-discovery',{...discovered,reviewedIds,pending:discovered.pending.filter(x=>x.id!==decision.id)},discovered.lastCheckedAt);
 return reply({id:decision.id,decision:decision.decision,stage:decision.record?.stage||null,reviewedAt:decision.reviewedAt});
}

if(u.pathname==='/api/admin/refresh'){const job=u.searchParams.get('job');if(job&&!['whales','whales-2'].includes(job))return reply({error:'Unsupported manual job'},400);return reply(await runScheduled(env,job==='whales'?{cron:'17 */3 * * *',scheduledTime:Date.now()}:job==='whales-2'?{cron:'27 */3 * * *',scheduledTime:Date.now()}:{cron:'manual-test',scheduledTime:Date.now()}));}if(!u.pathname.startsWith('/api/admin/import/')||!new Set([...publicFiles,'buybacks','whales']).has(name))return reply({error:'Unknown import dataset'},404);const text=await req.text();if(new TextEncoder().encode(text).length>1900000)return reply({error:'Import too large'},413);const d=JSON.parse(text);if(name==='performance'&&(!Array.isArray(d.daily)||!Array.isArray(d.months)||!d.meta?.through))return reply({error:'Invalid performance shape'},400);if(name==='whales'&&!Array.isArray(d.roster))return reply({error:'Verified roster required'},400);if(name==='supply-daily'){
  const expected=req.headers.get('If-Match')?.replace(/^"|"$/g,'');
  if(!expected)return reply({error:'If-Match revision required'},428);
  try{
    const result=await writeIfCurrent(env.DB,name,d,expected,d.meta?.through||d.through||null);
    return result.conflict?reply({error:'Dataset changed during publication'},409):reply(result);
  }catch(error){
    const kind=supplyImportErrorKind(error);
    const ray=req.headers.get('CF-Ray');
    console.error(JSON.stringify({event:'verified_supply_import_failed',kind,ray:/^[a-f0-9]+-[A-Z]+$/i.test(ray||'')?ray:null}));
    return reply({error:'Verified supply import failed',kind},503);
  }
}
return reply({hash:await write(env.DB,name,d,d.meta?.through||d.through||null)})}return reply({error:'Not found'},404)}catch(e){return reply({error:'Data request failed; inspect source health'},503)}}};
