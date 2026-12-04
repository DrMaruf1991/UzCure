const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),ts=require('typescript'),vm=require('node:vm');
const {createLoader}=require('./support/tsx-harness.cjs');
const {masterEditFields,presentationAllowsEdit}=createLoader().load('src/lib/plan-presentation.ts');
const file=path.resolve(__dirname,'../src/components/uz/plan-workspace.tsx');
const source=fs.readFileSync(file,'utf8'),ast=ts.createSourceFile(file,source,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);
let callback;function visit(n){if(ts.isVariableDeclaration(n)&&n.name.getText(ast)==='commitPlan')callback=n.initializer.arguments[0];ts.forEachChild(n,visit)}visit(ast);assert.ok(callback);
const compiled=ts.transpile('const commit='+callback.getText(ast),{target:ts.ScriptTarget.ES2022});
async function run(result,declared){let requests=[],changed=[],mutated=false,failure;const ctx=vm.createContext({result,declaredEditLanguage:declared,jobId:'job',revision:0,masterEditFields,presentationAllowsEdit,setFailure:x=>failure=x,setBusy:()=>{},t:(_k,x)=>x,withoutApplicability:x=>x,crypto:{randomUUID:()=> 'synthetic'},apiFetch:async(_url,options)=>{requests.push(JSON.parse(options.body));return {ok:true,json:async()=>({edit_count:1})}},onResultChanged:(...args)=>changed.push(args)});vm.runInContext(compiled,ctx);const original=JSON.stringify(result);const ok=await vm.runInContext('commit',ctx)(draft=>{mutated=true;draft.summary='Preserved doctor text'});assert.equal(JSON.stringify(result),original);return {ok,requests,changed,mutated,failure};}
(async()=>{
for(const missing of [undefined,null,'','fr']){const r=await run({summary:'Unsaved source'},missing);assert.equal(r.ok,false);assert.equal(r.requests.length,0);assert.equal(r.changed.length,0);assert.equal(r.mutated,false);assert.match(r.failure,/Choose the language/)}
console.log('PASS missing/invalid declaration blocks actual POST and keeps edit open');
for(const lang of ['en','ru','uz','uz-cyrl']){const r=await run({},lang);assert.equal(r.ok,true);assert.equal(r.requests[0].edited_language,lang);assert.equal(r.requests[0].edited_result.summary,'Preserved doctor text');assert.equal(r.changed[0][1],1)}
console.log('PASS all four declared languages travel on actual edit request with preserved text');
const presentation={contract_version:'clinical_master/1',scope:'plan_body',master_revision:'a'.repeat(64),presentation_revision:'b'.repeat(64),requested_language:'ru',displayed_language:'en',requested_state:'MISSING',authority:'generated',editable:true,available_languages:['en']};
const r=await run({__meta:{presentation}},'uz-cyrl');assert.equal(r.ok,true);assert.equal(r.requests[0].edited_language,'en');assert.equal(r.requests[0].expected_master_revision,'a'.repeat(64));
console.log('PASS existing master language and revision override unrelated declaration');
})().catch(e=>{console.error(e);process.exitCode=1});
