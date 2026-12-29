import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {LocalD1} from './sqlite-d1.mjs';
import {write,read,writeIfCurrent,currentRevision} from '../../worker/storage.mjs';
const base=await readFile('migrations/0001_ingestion.sql','utf8');
const migration=await readFile('migrations/0002_bounded_revisions.sql','utf8');
const newDB=()=>{const db=new LocalD1(':memory:');db.sqlite.exec(base);db.sqlite.exec(migration);return db};
const activate=db=>db.sqlite.exec('INSERT INTO dataset_retention(id,enabled) VALUES(1,1)');
const count=(db,name)=>db.sqlite.prepare('SELECT COUNT(*) n FROM dataset_versions WHERE name=?').get(name).n;
test('archive is inert by default and refuses activation on a multi-revision database',async()=>{
 const db=newDB();
 try{
  assert.throws(()=>activate(db),/fresh verified cutover/);
  for(let i=0;i<7;i++)await write(db,'sample',{i});
  assert.equal(count(db,'sample'),7);
  assert.throws(()=>activate(db),/fresh verified cutover/);
  assert.deepEqual(await read(db,'sample'),{i:6});
 }finally{db.close()}
});
test('fresh cutover bounds future versions while keeping complete current observations and unrelated datasets',async()=>{
 const db=newDB();
 try{
  const daily=[{date:'2026-12-03',mint:1,burn:0},{date:'2026-12-04',mint:2,burn:0}];
  const initial=await write(db,'supply-daily',{daily,checked:0});
  const other=await write(db,'unchanged',{value:7});
  activate(db);
  for(let i=1;i<=100;i++){
   await write(db,'supply-daily',{daily,checked:i,padding:'x'.repeat(100000)});
   assert.ok(count(db,'supply-daily')<=4);
  }
  assert.deepEqual((await read(db,'supply-daily')).daily,daily);
  assert.equal((await read(db,'supply-daily')).checked,100);
  assert.equal(await currentRevision(db,'unchanged'),other);
  assert.deepEqual(await read(db,'unchanged'),{value:7});
  const before=count(db,'supply-daily'),current=await currentRevision(db,'supply-daily');
  const r=await writeIfCurrent(db,'supply-daily',{daily:[]},initial);
  assert.deepEqual(r,{conflict:true});
  assert.equal(count(db,'supply-daily'),before);
  assert.equal(await currentRevision(db,'supply-daily'),current);
  const next=await writeIfCurrent(db,'supply-daily',{daily,checked:101},current);
  assert.equal(await currentRevision(db,'supply-daily'),next.hash);
  assert.deepEqual((await read(db,'supply-daily')).daily,daily);
  assert.ok(count(db,'supply-daily')<=4);
 }finally{db.close()}
});
test('old current pointer survives ties, failed CAS and idempotent writes',async()=>{
 const db=newDB();
 try{
 const first=await write(db,'sample',{v:1});activate(db);
 for(let i=2;i<20;i++)await write(db,'sample',{v:i});
 const current=await currentRevision(db,'sample');
 await write(db,'sample',{v:19});
 assert.equal(await currentRevision(db,'sample'),current);
 await assert.rejects(()=>write(db,'sample',{oversize:'x'.repeat(2000000)}));
 assert.equal(await currentRevision(db,'sample'),current);
 assert.deepEqual(await read(db,'sample'),{v:19});
 assert.ok(count(db,'sample')<=4);
 }finally{db.close()}
});
