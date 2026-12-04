const assert = require('node:assert/strict');
const React = require('react');
const { createLoader, i18nOverride, dictionaries, runner } = require('./support/tsx-harness.cjs');
const { check, checkAsync, finish } = runner('patient plan history');
const nodes = node => !node || typeof node !== 'object' ? [] : [node, ...React.Children.toArray(node.props?.children).flatMap(nodes), ...nodes(node.props?.action)];
const lang = {lang:'en'};
let slots, cursor, effects, writes;
let reads=[], responsePlan=null;
let queryPlanId='1';
const loader = createLoader({
 react: {...React, useState(initial) {const i=cursor++; return [slots[i] ?? initial, value=>{slots[i]=value;}];}, useCallback:fn=>fn, useMemo:fn=>fn(), useEffect:fn=>effects.push(fn)},
 '@/lib/i18n':i18nOverride(lang),
 'next/navigation':{useRouter:()=>({replace(){}}),useSearchParams:()=>new URLSearchParams(queryPlanId===null?'':`plan=${queryPlanId}`)},
 '@/components/uz/session':{useSession:()=>({role:'patient'})},
 '@/lib/api':{apiFetch:async (url,options)=>{if(options?.method==='POST') writes.push(url); else reads.push(url); return {ok:true,json:async()=>responsePlan ? {plan:responsePlan} : {}};},apiUrl:x=>x,apiHeaders:()=>({})},
}, {window:{location:{search:'?plan=1'}},crypto:{randomUUID:()=> 'test'}});
const {PatientPlan}=loader.load('src/components/uz/patient-plan.tsx');
const {PatientDocumentsGate}=loader.load('src/components/patient-documents-gate.tsx');
function renderPlan(plan,replacedBy=null) {cursor=0;effects=[];writes=[];slots=[0,{nonce:0,data:{plan},failed:false,replacedBy,queryPlanId},null,'','','',null];return PatientPlan();}
const old=JSON.parse(require('node:fs').readFileSync(require('node:path').join(__dirname,'../contracts/plan-review/1.2.0/fixtures/patient/plan-history-expired.json'),'utf8')).body.plan;
(async()=>{
 for(const language of ['en','ru','uz','uz-Cyrl']) {
  lang.lang=language;
  check(`${language}: history preserves content, labels history and links server replacement`,()=>{
   const list=nodes(renderPlan(old,old.superseded_by_plan_id));
   assert.ok(list.some(n=>n.props['data-testid']==='patient-plan'));
   assert.ok(list.some(n=>n.props['data-plan-history']===true));
   assert.ok(list.some(n=>n.props.children===dictionaries[language].docStatusExpired));
   assert.ok(list.some(n=>n.props.title===dictionaries[language].ptPlanHistoryTitle));
   const link=list.find(n=>n.props['data-current-plan-id']===old.superseded_by_plan_id);
   assert.ok(link);assert.equal(link.props.href,`/dashboard/patient-plan?plan=${old.superseded_by_plan_id}`);
   assert.ok(!list.some(n=>n.type==='form'||n.props.id==='plan-start-date'));
  });
 }
 check('expired document opens its own identity; undelivered remains closed',()=>{
  cursor=0;effects=[];slots=['ready',['expired','delivered','active','draft','approved'].map((status,i)=>({id:`plan_${i+4}`,doc_type:'plan',title:status,date:'2026-10-06',status_key:status})),null,'','all'];
  const list=nodes(PatientDocumentsGate());
  for(const id of [4,5,6]) assert.ok(list.some(n=>n.props.href===`/dashboard/patient-plan?plan=${id}`),String(id));
  for(const id of [7,8]) assert.ok(!list.some(n=>n.props.href===`/dashboard/patient-plan?plan=${id}`));
 });
 await checkAsync('history cannot record delivery opened even if status still delivered',async()=>{
  renderPlan({...old,status:'delivered'});
  effects[1]();await new Promise(resolve=>setTimeout(resolve,0));
  assert.deepEqual(writes,[]);
 });
 check('delivered history has no acknowledgement or schedule form',()=>{
  const list=nodes(renderPlan({...old,status:'delivered'}));
  assert.ok(!list.some(n=>n.type==='form'||n.props.id==='plan-start-date'));
 });
 check('current delivered keeps actionable start form',()=>{
  const list=nodes(renderPlan({...old,status:'delivered',is_current_version:true,superseded_by_plan_id:null}));
  assert.ok(list.some(n=>n.type==='form'));assert.ok(!list.some(n=>n.props['data-plan-history']));
 });
 check('legacy replaced plan without server history metadata stays guarded',()=>{
  const list=nodes(renderPlan({plan_id:4,status:'delivered'},5));
  assert.ok(!list.some(n=>n.props['data-testid']==='patient-plan'));
 });
 await checkAsync('explicit server history loads without requiring latest endpoint and preserves replacement id',async()=>{
  responsePlan=old;reads=[];renderPlan(old);
  effects[0]();await new Promise(resolve=>setTimeout(resolve,0));
  assert.deepEqual(reads,['/plans/my/current?plan_id=1']);
  assert.equal(slots[1].replacedBy,old.superseded_by_plan_id);assert.equal(slots[1].data.plan.condition_name,old.condition_name);
 });
 await checkAsync('explicit current flag also avoids redundant latest request',async()=>{
  responsePlan={...old,status:'delivered',is_current_version:true,superseded_by_plan_id:null};reads=[];renderPlan(responsePlan);
  effects[0]();await new Promise(resolve=>setTimeout(resolve,0));
  assert.deepEqual(reads,['/plans/my/current?plan_id=1']);assert.equal(slots[1].replacedBy,null);
 });
 check('null or invalid replacement never invents a current-plan link',()=>{
  for(const id of [null,undefined,0,-1,1.5,old.plan_id]) {
   const list=nodes(renderPlan({...old,superseded_by_plan_id:id}));
   assert.ok(!list.some(n=>n.props['data-current-plan-id']!==undefined));
   assert.ok(list.some(n=>n.props['data-plan-history']===true));
  }
 });
 check('replacement link declares exact server id without mutating current tab on click',()=>{
  const list=nodes(renderPlan(old,old.superseded_by_plan_id));
  const link=list.find(n=>n.props['data-current-plan-id']===old.superseded_by_plan_id);
  assert.equal(link.props.href,`/dashboard/patient-plan?plan=${old.superseded_by_plan_id}`);
  assert.equal(link.props.onClick,undefined);
 });
 await checkAsync('URL identity change hides the prior result and prevents stale delivery writes',async()=>{
  queryPlanId='2'; renderPlan({...old,plan_id:2,status:'delivered',is_current_version:true,superseded_by_plan_id:null});
  queryPlanId='1';cursor=0;effects=[];writes=[];
  const list=nodes(PatientPlan());
  assert.ok(!list.some(n=>n.props['data-testid']==='patient-plan'));
  assert.ok(!list.some(n=>n.type==='form'));
  effects[1]();await new Promise(resolve=>setTimeout(resolve,0));
  assert.deepEqual(writes,[]);
 });
 await checkAsync('URL identity drives subsequent fetch without a sticky override',async()=>{
  queryPlanId='2';responsePlan={...old,plan_id:2,is_current_version:true,status:'delivered',superseded_by_plan_id:null};reads=[];renderPlan(responsePlan);
  effects[0]();await new Promise(resolve=>setTimeout(resolve,0));
  assert.deepEqual(reads,['/plans/my/current?plan_id=2']);assert.equal(slots[1].queryPlanId,'2');
 });
 finish();
})();
