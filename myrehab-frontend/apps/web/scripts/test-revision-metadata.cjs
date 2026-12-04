const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('typescript');
const vm = require('node:vm');
// Execute the real transport helper in isolation, not a rewritten implementation.
const file=path.resolve(__dirname,'../src/components/uz/plan-workspace.tsx');
const source=fs.readFileSync(file,'utf8');
const ast=ts.createSourceFile(file,source,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);
const helper=ast.statements.find(node=>ts.isFunctionDeclaration(node)&&node.name?.text==='currentRevisionOf');
assert.ok(helper);
const compiled=ts.transpile(helper.getText(ast),{target:ts.ScriptTarget.ES2022});
let answer={ok:true,json:async()=>({})};
const {createLoader}=require('./support/tsx-harness.cjs');
const {readJobRecord}=createLoader().load('src/lib/job-contract.ts');
const context=vm.createContext({apiFetch:async()=>answer,encodeURIComponent,Number,readJobRecord});
vm.runInContext(compiled,context);
(async()=>{
  for(const value of [undefined,null,'5',-1,1.5,NaN,Infinity]) {
    answer={ok:true,json:async()=>({job_id:'job',status:'succeeded',progress_step:'done',edit_count:value})};
    assert.equal(await context.currentRevisionOf('job'),null,`invalid revision ${String(value)} must remain unknown`);
  }
  for(const value of [0,5]) {
    answer={ok:true,json:async()=>({job_id:'job',status:'succeeded',progress_step:'done',edit_count:value})};
    assert.equal(await context.currentRevisionOf('job'),value);
  }
  answer={ok:false};assert.equal(await context.currentRevisionOf('job'),null);
  console.log('Revision metadata: 10 cases passed; absence never becomes revision zero.');
})().catch(error=>{console.error(error);process.exitCode=1});
