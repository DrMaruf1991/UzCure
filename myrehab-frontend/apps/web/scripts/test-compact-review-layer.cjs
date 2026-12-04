/* THE REVIEW, IN THE OWNER'S TABBED STRUCTURE (outputs/reference-plan-ui,
   2026-10-11). Overview carries ONE Doctor attention panel listing exactly the
   server's safety decisions (plan-review/1.2.0 gate=safety_decision), counted
   by counts.by_gate; the Evidence & review tab draws every server task once
   and holds the decision. Only the tab in view is mounted (UI-R4). Four languages. */
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),React=require('react');
const {renderToStaticMarkup}=require('react-dom/server');
const {createLoader,i18nOverride,root}=require('./support/tsx-harness.cjs');
const location={hash:'#overview',pathname:'/',search:''};
const state={lang:'en'};const loader=createLoader({'@/lib/i18n':i18nOverride(state),'next/navigation':{useRouter:()=>({push(){},replace(){},refresh(){}}),useSearchParams:()=>new URLSearchParams(),usePathname:()=>'/'}},{window:{location,matchMedia:()=>({matches:true})}});
const {PlanWorkspace}=loader.load('src/components/uz/plan-workspace.tsx');
const folder=path.join(root,'contracts/plan-review/1.2.0/fixtures/jobs');
const job=fs.readdirSync(folder).map(n=>JSON.parse(fs.readFileSync(path.join(folder,n)))).find(j=>j.review?.decision_queue.some(t=>t.kind==='acute_review'));
const render=(tab)=>{location.hash='#'+tab;return renderToStaticMarkup(React.createElement(PlanWorkspace,{result:job.result||{},review:job.review,jobId:job.job_id,revision:job.edit_count,canEdit:true,lifecycleStatus:job.status,documentLangCode:'en',decisionPanel:React.createElement('div',{id:'plan-decision'})}));};
const safety=job.review.decision_queue.filter(t=>t.gate==='safety_decision');
assert.ok(safety.length>0,'the fixture has a safety decision');
for(const language of ['en','ru','uz','uz-Cyrl']){state.lang=language;
  const overview=render('overview');
  assert.equal((overview.match(/data-plan-safety-bar=""/g)||[]).length,1,'one comprehensive safety disclosure');
  const items=[...overview.matchAll(/data-review-task="([^"]*)"/g)].map(m=>m[1]);
  assert.deepEqual(items,job.review.decision_queue.map(t=>t.id),'disclosure contains exactly the authoritative decisions, in server order');
  assert.ok(overview.includes('data-plan-attention-count="'+job.review.counts.total+'"'),'server count');
  assert.ok(!/data-plan-review-count=|data-plan-tab-count=/.test(overview),'the decision count is said once, in Doctor attention');
  assert.ok(!/<details[^>]*data-plan-safety-bar=""[^>]*\bopen(?:=|\s|>)/.test(overview),'safety is compact by default');
  const review=render('review');
  for(const task of job.review.decision_queue)assert.equal((review.match(new RegExp('data-review-task="'+task.id+'"','g'))||[]).length,1,'task drawn once: '+task.id);
  assert.ok(review.includes('id="plan-decision"'),'decision anchor on the review tab');
  console.log('PASS one attention panel, server-gated counts and every task drawn once '+language);
}
