const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),React=require('react');
const {renderToStaticMarkup}=require('react-dom/server');
const {createLoader,i18nOverride,root}=require('./support/tsx-harness.cjs');
/* Tabs are addresses (#overview, #rehab, #safety, #meds, #review). */
const location={hash:'#overview',pathname:'/',search:''};
const state={lang:'en'};const loader=createLoader({'@/lib/i18n':i18nOverride(state),'next/navigation':{useRouter:()=>({push(){},replace(){},refresh(){}}),useSearchParams:()=>new URLSearchParams(),usePathname:()=>'/'}},{window:{location,matchMedia:()=>({matches:true})}});
const {PlanWorkspace}=loader.load('src/components/uz/plan-workspace.tsx');
const folder=path.join(root,'contracts/plan-review/1.2.0/fixtures/jobs');
const job=fs.readdirSync(folder).map(n=>JSON.parse(fs.readFileSync(path.join(folder,n)))).find(j=>j.review?.decision_queue.some(t=>t.kind==='acute_review'));

let checked=0;
for(const language of ['en','ru','uz','uz-Cyrl']){
  state.lang=language;
  for(const count of [0,1,5]){
    const result=structuredClone(job.result);
    const phase=structuredClone(result.phases[0]);
    result.phases=Array.from({length:count},(_,index)=>({...structuredClone(phase),name:'Returned phase '+(index+1)}));
    delete result.diet_plan;
    delete result.assessments;
    delete result.monitoring;
    const at=(tab)=>{location.hash='#'+tab;return renderToStaticMarkup(React.createElement(PlanWorkspace,{result,review:job.review,jobId:job.job_id,revision:job.edit_count,canEdit:false,lifecycleStatus:job.status,documentLangCode:'en'}));};
    const html=at('overview');
    location.hash='#overview';
    assert.equal((html.match(/data-phase-card=/g)||[]).length,count > 1 ? count : 0,'each supplied phase gets navigation when there is a phase choice');
    assert.equal((html.match(/data-phase-index=/g)||[]).length,count ? 1 : 0,'the actual selected phase renders; no invented phase');
    assert.ok(!html.includes('data-plan-section="diet"'),'absent nutrition must not create a clinical section');
    assert.ok(!html.includes('data-plan-section="assessments"'),'absent monitoring/assessments must not create a clinical section');
    checked++;
  }
}
console.log('PASS '+checked+' schema-driven render checks; clinical fixture is English, not multilingual clinical proof');
