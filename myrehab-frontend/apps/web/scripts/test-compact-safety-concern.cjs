/* The acute concern is named on the first screen, in the case's own words:
   the Doctor attention item of the acute review reads the server's
   safety_review concern, so the doctor sees what is being decided before
   opening the review. Four languages. */
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),React=require('react');
const {renderToStaticMarkup}=require('react-dom/server');
const {createLoader,i18nOverride,root}=require('./support/tsx-harness.cjs');
const location={hash:'#overview',pathname:'/',search:''};
const state={lang:'en'};const loader=createLoader({'@/lib/i18n':i18nOverride(state),'next/navigation':{useRouter:()=>({push(){},replace(){},refresh(){}}),useSearchParams:()=>new URLSearchParams(),usePathname:()=>'/'}},{window:{location,matchMedia:()=>({matches:true})}});
const {PlanWorkspace}=loader.load('src/components/uz/plan-workspace.tsx');
const folder=path.join(root,'contracts/plan-review/1.2.0/fixtures/jobs');
const job=fs.readdirSync(folder).map(n=>JSON.parse(fs.readFileSync(path.join(folder,n)))).find(j=>j.review?.decision_queue.some(t=>t.kind==='acute_review'));
const concern='Synthetic current concern requiring Doctor assessment';
job.result.__meta.artifact.safety_review.concerns[0].concern=concern;
for(const language of ['en','ru','uz','uz-Cyrl']){state.lang=language;
  const html=renderToStaticMarkup(React.createElement(PlanWorkspace,{result:job.result||{},review:job.review,jobId:job.job_id,revision:job.edit_count,canEdit:true,lifecycleStatus:job.status,documentLangCode:'en'}));
  const item=html.split('data-plan-safety-bar=""')[1]?.split('</summary>')[0]||'';
  assert.ok(item.includes(concern),'current clinical concern visible on the first screen');
  console.log('PASS the acute concern is named in Doctor attention '+language);
}
