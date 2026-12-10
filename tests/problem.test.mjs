// /tests/problem.test.mjs
import test from './select-test.mjs';
import assert from 'node:assert/strict';

test('problem report submits, resets and reports delivery failures',async()=>{
  const original={document:globalThis.document,fetch:globalThis.fetch,FormData:globalThis.FormData};
  let handler, resets=0, prevented=0, ok=true, reject=false;
  const output={textContent:''},form={addEventListener(name,fn){assert.equal(name,'submit');handler=fn;},reset(){resets++;}};
  globalThis.document={querySelector:s=>s==='#problem'?form:output};
  globalThis.FormData=class{constructor(target){assert.equal(target,form);return [['category','general'],['message','Test report']];}};
  globalThis.fetch=async(url,options)=>{assert.equal(url,'/api/problem');assert.equal(options.method,'POST');assert.deepEqual(JSON.parse(options.body),{category:'general',message:'Test report'});if(reject)throw Error('offline');return {ok};};
  try{
    await import('../frontend/problem.mjs');
    const submit=()=>handler({preventDefault(){prevented++;}});
    await submit();assert.equal(output.textContent,'Thank you. Your report was submitted.');assert.equal(resets,1);
    ok=false;await submit();assert.equal(output.textContent,'Could not submit. Please try again.');assert.equal(resets,1);
    reject=true;await submit();assert.equal(output.textContent,'Could not submit. Please try again.');assert.equal(prevented,3);
  }finally{Object.assign(globalThis,original);}
});
