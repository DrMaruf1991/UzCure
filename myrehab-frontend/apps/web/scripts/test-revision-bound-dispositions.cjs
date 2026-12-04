const assert=require('node:assert/strict');
const {createLoader,runner}=require('./support/tsx-harness.cjs');
const {dispositionScope,dispositionsFor,updateDispositions}=createLoader().load('src/lib/use-revision-bound-dispositions.ts');
const {check,finish}=runner('finding decisions belong to one job revision');
const scope=dispositionScope('job-a',2);
const initial={scope,values:{sameId:{disposition:'acknowledged',note:'Reviewed'}}};
check('same job and revision preserves decisions',()=>assert.equal(dispositionsFor(initial,scope),initial.values));
check('a changed revision immediately invalidates even identical finding ids',()=>assert.equal(Object.keys(dispositionsFor(initial,dispositionScope('job-a',3))).length,0));
check('another job immediately invalidates even the same revision and finding ids',()=>assert.equal(Object.keys(dispositionsFor(initial,dispositionScope('job-b',2))).length,0));
check('an update on the new revision starts with an empty map',()=>{
 const nextScope=dispositionScope('job-a',3);
 const next=updateDispositions(initial,nextScope,old=>({...old,newId:{disposition:'amended',note:'New review'}}));
 assert.equal(next.scope,nextScope);assert.deepEqual(Object.keys(next.values),['newId']);
});
check('functional and replacement updates remain supported within a revision',()=>{
 const next=updateDispositions(initial,scope,old=>({...old,sameId:{...old.sameId,note:'Updated'}}));
 assert.equal(next.values.sameId.note,'Updated');
 assert.equal(Object.keys(updateDispositions(next,scope,{}).values).length,0);
});
check('unknown revision cannot inherit a known revision',()=>assert.equal(Object.keys(dispositionsFor(initial,dispositionScope('job-a',undefined))).length,0));
finish();
