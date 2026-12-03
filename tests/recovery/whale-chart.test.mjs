import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
const js=readFileSync('dist/whales.js','utf8');
class Element {
 constructor(tag){this.tagName=tag;this.children=[];this.style={};this.attrs={};this.hidden=false;this.classList={remove(){},toggle(){}}}
 append(...nodes){this.children.push(...nodes)}
 replaceChildren(...nodes){this.children=nodes}
 setAttribute(key,value){this.attrs[key]=value}
}
async function render(snapshot,{ok=true}={}){
 const slot=new Element('section');
 runInNewContext(js,{
  document:{getElementById:()=>slot,createElement:t=>new Element(t),body:new Element('body')},
  fetch:async()=>({ok,json:async()=>snapshot}),setInterval(){},AbortSignal
 });
 await new Promise(resolve=>setImmediate(resolve));
 return slot;
}
const sample={M:{complete:true,from:'2026-10-24T18:27:12Z',through:'2026-11-23T18:27:12Z',
 net:413475.970366,incoming:413475.970366,outgoing:0,wallets:Array(47),roster:Array(47)}};
test('real stale whale sample has an explicit data cutoff and cohort',async()=>{
 const slot=await render({periods:sample});
 assert.equal(slot.children[1].textContent,'+413.5K NEAR');
 assert.match(slot.children[2].textContent,/Stale · Through 23 Nov 2026, 18:27 UTC · 47\/47 wallets/);
});
test('incomplete coverage and fetch failure never render a zero number',async()=>{
 const a=await render({periods:{M:{...sample.M,complete:false}}});
 assert.equal(a.children[1].textContent,'—');
 assert.match(a.children[2].textContent,/incomplete/);
 const b=await render({}, {ok:false});
 assert.equal(b.children[1].textContent,'—');
 assert.match(b.children[2].textContent,/unavailable/);
});
