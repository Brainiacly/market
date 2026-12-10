// /tests/admin-settings.test.mjs
import test from './select-test.mjs';
import assert from 'node:assert/strict';
import {setupTrainingSettings,mountTrainingSettings} from '../frontend/admin-settings.mjs';
const wait=()=>new Promise(resolve=>setImmediate(resolve));
function fixture(previous,failStorage=false){
  const values=new Map();if(previous!==undefined)values.set('marketmirror.admin.training-draft.v2',previous);
  const fields=[{name:'token',value:'csrf'},{name:'epochs',value:'2000',type:'number'},{name:'feature_cpi',type:'checkbox',value:'1',checked:false},{name:'feature_gas',type:'checkbox',value:'1',checked:false},{name:'other',value:'unchanged'},{name:''}];
  const events={},docEvents={},calls=[],nav=[];let valid=true;const status={};
  const form={elements:fields,checkValidity:()=>valid,addEventListener:(k,fn)=>events[k]=fn,requestSubmit:button=>{calls.push(button);return events.submit({submitter:button,preventDefault(){}})}};
  const env={FormData:class {constructor(){return fields.filter(f=>f.name&&(f.type!=='checkbox'||f.checked)).map(f=>[f.name,f.value])}},sessionStorage:{getItem:k=>{if(failStorage)throw Error('blocked');return values.get(k)},setItem:(k,v)=>{if(failStorage)throw Error('blocked');values.set(k,v)},removeItem:k=>{if(failStorage)throw Error('blocked');values.delete(k)}},fetch:async(...args)=>{calls.push(args);return {ok:true,json:async()=>({saved:true})}},document:{addEventListener:(k,fn)=>docEvents[k]=fn},location:{assign:url=>nav.push(url)}};
  return {form,env,status,events,docEvents,calls,nav,values,fields,setValid:v=>valid=v};
}
function click(overrides={},link={href:'/learn',getAttribute:()=>'/learn'}){return {target:{closest:()=>link},preventDefault(){},...overrides};}
test('training settings autosave, restored draft, navigation and submission',async()=>{
  const f=fixture(JSON.stringify({epochs:'77',feature_cpi:'1'}));setupTrainingSettings(f.form,f.status,f.env);await wait();
  assert.equal(f.fields[1].value,'77');assert.equal(f.fields[2].checked,true);assert.equal(f.fields[3].checked,false);assert.equal(f.values.size,0);assert.equal(f.status.textContent,'Training settings saved.');
  f.fields[1].value='88';f.events.input();await f.events.change();assert.equal(f.calls.at(-1)[1].body.get('epochs'),'88');
  f.fields[1].value='99';f.events.input();
  for(const overrides of [{defaultPrevented:true},{ctrlKey:true},{metaKey:true},{shiftKey:true},{altKey:true}])await f.docEvents.click(click(overrides));
  await f.docEvents.click(click({},null));await f.docEvents.click(click({},{target:'_blank'}));await f.docEvents.click(click({},{getAttribute:()=> '#section'}));assert.deepEqual(f.nav,[]);
  await f.docEvents.click(click());assert.deepEqual(f.nav,['/learn']);
  await f.docEvents.click(click());assert.deepEqual(f.nav,['/learn']);
  await f.events.submit({submitter:'button',preventDefault(){}});assert.equal(f.calls.at(-1),'button');
});
test('invalid, blocked and failed autosaves retain draft; pending changes are serialized',async()=>{
  const f=fixture(undefined,true);setupTrainingSettings(f.form,f.status,f.env);f.setValid(false);await f.events.change();assert.match(f.status.textContent,/Not saved/);f.setValid(true);await f.events.change();assert.match(f.status.textContent,/saved/);
  const g=fixture('{');setupTrainingSettings(g.form,g.status,g.env);
  g.env.fetch=async()=>({ok:false});await g.events.change();assert.match(g.status.textContent,/Not saved/);
  g.env.fetch=async()=>({ok:true,json:async()=>({saved:false})});await g.events.change();assert.match(g.status.textContent,/Not saved/);
  let finish;g.env.fetch=()=>new Promise(resolve=>finish=resolve);const a=g.events.change();await wait();g.fields[1].value='5';const b=g.events.change();await wait();finish({ok:true,json:async()=>({saved:true})});await a;await wait();finish({ok:true,json:async()=>({saved:true})});await b;assert.match(g.status.textContent,/saved/);
  g.env.fetch=()=>new Promise(resolve=>finish=resolve);const c=g.events.change();await wait();g.fields[1].value='6';g.events.input();finish({ok:true,json:async()=>({saved:true})});await c;assert.equal(g.values.size,1);
  g.env.fetch=async()=>({ok:false});const d=g.events.change(),e=g.events.change();await Promise.all([d,e]);assert.match(g.status.textContent,/Not saved/);
});
test('admin module mounts only when training form exists',()=>{
  mountTrainingSettings({document:{getElementById:()=>null}});
  const f=fixture();f.env.document.getElementById=id=>id==='manual-training-form'?f.form:f.status;
  mountTrainingSettings(f.env);assert.equal(typeof f.events.change,'function');
});
