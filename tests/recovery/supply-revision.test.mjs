import test from 'node:test';
import assert from 'node:assert/strict';
import {webcrypto} from 'node:crypto';
import {writeIfCurrent,currentRevision} from '../../worker/storage.mjs';
if(!globalThis.crypto)globalThis.crypto=webcrypto;

function fakeDb(initial='a'.repeat(64)){
  let current=initial;
  const db={
    prepare(sql){
      const statement={sql,values:[],bind(...values){this.values=values;return this;},
        async first(){return {hash:current}},
      };
      return statement;
    },
    async batch(statements){
      const update=statements[1];
      const [next,name,expected]=update.values;
      assert.equal(name,'supply-daily');
      const changes=current===expected?1:0;
      if(changes)current=next;
      return [{meta:{changes:0}},{meta:{changes}}];
    }
  };
  return {db,revision:()=>current,interfere(hash){current=hash}};
}
test('matching revision advances pointer',async()=>{
  const f=fakeDb();
  const result=await writeIfCurrent(f.db,'supply-daily',{daily:[{date:'2026-11-17'}]},'a'.repeat(64));
  assert.match(result.hash,/^[a-f0-9]{64}$/);
  assert.equal(f.revision(),result.hash);
});
test('stale revision is rejected and newer pointer survives',async()=>{
  const f=fakeDb();
  f.interfere('b'.repeat(64));
  const result=await writeIfCurrent(f.db,'supply-daily',{daily:[]},'a'.repeat(64));
  assert.deepEqual(result,{conflict:true});
  assert.equal(f.revision(),'b'.repeat(64));
});
test('missing revision is refused before any database write',async()=>{
  const f=fakeDb();
  await assert.rejects(()=>writeIfCurrent(f.db,'supply-daily',{},null),/Expected revision/);
  assert.equal(f.revision(),'a'.repeat(64));
});
test('revision endpoint helper returns current pointer',async()=>{
  const f=fakeDb();
  assert.equal(await currentRevision(f.db,'supply-daily'),'a'.repeat(64));
});

test('Worker routes authenticated revision GET before the admin POST gate',async()=>{
  const {default:worker}=await import('../../worker/production.mjs');
  const f=fakeDb();const env={DB:f.db,OWNER_API_TOKEN:'synthetic-test-token'};
  const url='https://test.invalid/api/admin/revision/supply-daily';
  const headers={Authorization:'Bearer synthetic-test-token'};
  const ok=await worker.fetch(new Request(url,{headers}),env);
  assert.equal(ok.status,200);
  assert.deepEqual(await ok.json(),{hash:'a'.repeat(64)});
  assert.equal((await worker.fetch(new Request(url),env)).status,401);
  assert.equal((await worker.fetch(new Request(url,{method:'POST',headers}),env)).status,405);
});

test('Worker surfaces only safe D1 failure categories on a guarded import',async()=>{
  const {default:worker,supplyImportErrorKind}=await import('../../worker/production.mjs');
  const f=fakeDb();f.db.batch=async()=>{throw new Error('D1_ERROR', {cause:new Error('SQLITE_FULL: raw query must stay private')})};
  assert.equal(supplyImportErrorKind(new Error("exceeded D1's free tier daily row write limit")), 'd1_daily_limit');
  const response=await worker.fetch(new Request('https://test.invalid/api/admin/import/supply-daily',{
    method:'POST',headers:{Authorization:'Bearer synthetic-test-token','If-Match':'a'.repeat(64)},
    body:JSON.stringify({daily:[]})
  }),{DB:f.db,OWNER_API_TOKEN:'synthetic-test-token'});
  assert.equal(response.status,503);
  assert.deepEqual(await response.json(),{error:'Verified supply import failed',kind:'d1_storage_limit'});
  assert.equal(f.revision(),'a'.repeat(64));
});
