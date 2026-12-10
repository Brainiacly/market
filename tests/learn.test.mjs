// /tests/learn.test.mjs
import test from './select-test.mjs';
import assert from 'node:assert/strict';
function fixture(hash='') {
    let current=null, handler, replaced;
    const topics=Object.fromEntries(['topic-mortgage','topic-equity'].map(id=>[id,{
        classList:{contains:()=>true},scrollTop:10,
        showModal(){current=this;},close(){current=null;},closest(){return null;}
    }]));
    const doc={location:{hash,pathname:'/learn',search:'?x=1'},defaultView:{history:{replaceState(...args){replaced=args;}}},
        getElementById:id=>topics[id] ?? (id==='topic-other'?{classList:{contains:()=>false}}:null),
        querySelector:()=>current,addEventListener:(_,fn)=>{handler=fn;}};
    function click(href, close=false, backdrop=false) {
        let prevented=false;
        const target=backdrop?current:{closest:selector=>selector==='.lesson-close'?(close?{}:null):(href?{getAttribute:()=>href}:null)};
        handler({target,preventDefault(){prevented=true;}});return prevented;
    }
    return {doc,topics,click,current:()=>current,replaced:()=>replaced};
}
test('learning dialogs open, switch, dismiss, and preserve ordinary links',async()=>{
    const f=fixture();globalThis.document=f.doc;
    try {
        const {initializeLearning}=await import('../frontend/learn.mjs');
        assert.equal(f.click('#topic-mortgage'),true);assert.equal(f.current(),f.topics['topic-mortgage']);assert.equal(f.current().scrollTop,0);
        assert.equal(f.click(null),false);assert.equal(f.click('/#results'),false);assert.ok(f.current());
        assert.equal(f.click('#topic-equity'),true);assert.equal(f.current(),f.topics['topic-equity']);
        f.click(null,true);assert.equal(f.current(),null);
        f.click('#topic-mortgage');f.click(null,false,true);assert.equal(f.current(),null);
        f.click('#topic-mortgage');assert.equal(f.click('/learn#learn'),true);assert.equal(f.current(),null);
        assert.equal(f.click('/learn#learn'),false);f.click('#topic-missing');f.click('#topic-other');assert.equal(f.current(),null);
        const direct=fixture('#topic-equity');initializeLearning(direct.doc);assert.equal(direct.current(),direct.topics['topic-equity']);assert.deepEqual(direct.replaced(),[null,'','/learn?x=1']);
    } finally {delete globalThis.document;}
});
