const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const React=require('react');
const {renderToStaticMarkup}=require('react-dom/server');
const {createLoader,i18nOverride,html$,runner}=require('./support/tsx-harness.cjs');
const state={lang:'en'};
const loader=createLoader({'@/lib/i18n':i18nOverride(state)},{Response});
const {readRefusal,RefusalText}=loader.load('src/lib/refusal.tsx');
const {PLAN_REFUSAL_COPY,planRefusalReasonText,REFUSAL_DETAIL_COPY,REFUSAL_FIELD_COPY,localizedRefusalCopy}=loader.load('src/lib/plan-refusal-copy.ts');
const {refusalStatement}=loader.load('src/lib/plan-refusal-details.ts');
const {checkAsync,finish}=runner('structured plan refusal contract');
const reply=body=>new Response(JSON.stringify(body),{status:409});
(async()=>{
 await checkAsync('preserves reason and bounded machine validation details',async()=>{
  const refusal=await readRefusal(reply({code:'JOB_NOT_APPROVABLE',reason:'STALE_REVISION',message:'STALE_REVISION',details:{current_revision:4,reviewed_revision:3,paths:['phases.0.exercises.1.reps'],stack:'PRIVATE OPERATOR TRACE',patient:'PRIVATE PATIENT'}}));
  assert.equal(refusal.reason,'STALE_REVISION');assert.equal(refusal.details.current_revision,4);
  assert.deepEqual(Array.from(refusal.details.paths),['phases.0.exercises.1.reps']);
  assert.equal(refusal.details.stack,undefined);assert.equal(refusal.details.patient,undefined);
 });
 await checkAsync('a known acute-review reason has actionable copy without raw operator text',async()=>{
  const refusal=await readRefusal(reply({code:'JOB_NOT_APPROVABLE',reason:'ACUTE_REVIEW_UNDECIDED',message:'PRIVATE OPERATOR TRACE'}));
  const html=renderToStaticMarkup(React.createElement(RefusalText,{refusal}));
  assert.match(html,/activation decision/i);assert.doesNotMatch(html,/PRIVATE OPERATOR TRACE/);
 });
 await checkAsync('unknown structured reason is explicit, not silently mapped to a known cause',async()=>{
  const refusal=await readRefusal(reply({code:'JOB_NOT_APPROVABLE',reason:'FUTURE_REASON',message:'PRIVATE OPERATOR TRACE'}));
  const html=renderToStaticMarkup(React.createElement(RefusalText,{refusal,showDiagnostics:false}));
  assert.match(html,/not recognized/i);assert.doesNotMatch(html,/PRIVATE OPERATOR TRACE/);
 });
 const reasons=`WRONG_STATE ALREADY_APPROVED PLAN_REJECTED NO_GENERATED_PLAN EPISODE_NOT_CURRENT REVIEWED_REVISION_REQUIRED STALE_REVISION APPROVAL_CLAIM_REFUSED APPROVAL_CLAIM_LOST PLAN_INCOMPLETE DRAFT_HAS_NO_PLAN NO_EXERCISE REQUIRED_SECTION_BLANK PRESENTATION_NOT_READY PRESENTATION_TEXT_HELD EDIT_TEXT_WRONG_SCRIPT SENTENCE_LANGUAGE_NOT_PENDING MASTER_EDIT_REQUIRED STALE_MASTER_REVISION TIMELINE_UNCONFIRMED EXERCISE_DRAFT_UNCONFIRMED DISCLOSURE_UNCONFIRMED SOURCE_PREPARATION_UNREVIEWED SELF_CHECK_UNREVIEWED ACUTE_REVIEW_UNDECIDED WATCHDOG_BLOCK FINDING_DISPOSITION_MISSING FINDING_DISPOSITION_INVALIDATED FINDING_STOPPED FINDING_DISPOSITION_UNKNOWN_FINDING FINDING_DISPOSITION_DUPLICATE FINDING_DISPOSITION_INVALID EDIT_SCHEMA_INVALID DOCTOR_PLAN_INCOMPLETE DOSE_TIME_INVALID MEDICATION_TIMING_UNCONFIRMED MEDICATION_TIMING_CONTRADICTORY VIDEO_NOT_CONFIRMED ACUTE_REVIEW_NOT_REQUIRED ACUTE_DECISION_INVALID ACUTE_NOTE_REQUIRED REGISTRY_SELECTION_UNAVAILABLE REGISTRY_EXERCISE_NOT_AVAILABLE SELECTION_POSITION_MISSING SELECTION_POSITION_INVALID REGISTRY_SELECTION_UNBINDABLE REGISTRY_SELECTION_INVALID_DRAFT MEDIA_REVIEW_CHANGED PATIENT_MISMATCH ACTIVATION_DECISION_CONFLICT ACTIVATION_RECEIPT_MISMATCH ACTIVATION_INCOMPLETE UNSPECIFIED CRITICAL_ACK_REQUIRED`.split(' ');
 for(const lang of ['en','ru','uz','uz-Cyrl']) await checkAsync(`${lang}: all 54 API reasons render localized guidance; validation paths remain meaningful`,async()=>{
  state.lang=lang;
  assert.deepEqual(Object.keys(PLAN_REFUSAL_COPY).sort(),[...reasons].sort());
  for(const reason of reasons){
   const refusal=await readRefusal(reply({code:'JOB_NOT_APPROVABLE',reason,message:'PRIVATE OPERATOR TRACE'}));
   assert.equal(refusal.reason,reason);
   const text=planRefusalReasonText(reason,lang);
   const html=renderToStaticMarkup(React.createElement(RefusalText,{refusal,showDiagnostics:false}));
   assert.ok(html.includes(text));assert.doesNotMatch(html,/PRIVATE OPERATOR TRACE/);
   if(lang!=='en') assert.notEqual(text,planRefusalReasonText(reason,'en'));
  }
  const refusal=await readRefusal(reply({code:'JOB_NOT_APPROVABLE',reason:'EDIT_SCHEMA_INVALID',details:{loc:['phases','0','exercises',1,'reps'],type:'missing'}}));
  const html=renderToStaticMarkup(React.createElement(RefusalText,{refusal,showDiagnostics:false}));
  assert.ok(html.includes(localizedRefusalCopy(REFUSAL_FIELD_COPY.reps,lang)));
  assert.ok(html.includes(localizedRefusalCopy(REFUSAL_DETAIL_COPY.required,lang)));
  assert.ok(html.includes('1 › '));assert.ok(html.includes('2 › '));
 });
 await checkAsync('nested refusals retain revision details; raw values and stack traces never render',async()=>{
  state.lang='en';
  const refusal=await readRefusal(reply({error:{code:'JOB_NOT_APPROVABLE',reason:'STALE_REVISION',message:'SECRET TRACE',details:{current_revision:0,reviewed_revision:0,input:'SECRET PATIENT',loc:['constructor','patient name: SECRET PATIENT'],type:'traceback-secret'}}}));
  assert.equal(refusal.details.current_revision,0);assert.equal(refusal.details.input,undefined);
  const html=renderToStaticMarkup(React.createElement(RefusalText,{refusal}));
  assert.match(html,/Reviewed revision: 0/);assert.match(html,/Current revision: 0/);
  assert.match(html,/Field not recognized/);assert.doesNotMatch(html,/SECRET|traceback-secret|constructor/);
  for(const status of [400,500]){
   const raw=await readRefusal(new Response(JSON.stringify({code:'INTERNAL_ERROR',message:'SECRET OPERATOR STACK'}),{status}));
   assert.doesNotMatch(renderToStaticMarkup(React.createElement(RefusalText,{refusal:raw})),/SECRET OPERATOR STACK/);
  }
 });
 await checkAsync('unknown and prototype-shaped codes never crash or expose raw text',async()=>{
  for(const code of ['FUTURE_CODE','constructor','__proto__']){
   const refusal=await readRefusal(reply({code,message:'SECRET'}));
   const html=renderToStaticMarkup(React.createElement(RefusalText,{refusal}));
   assert.match(html,/not recognized/);assert.doesNotMatch(html,/SECRET/);
  }
 });
 await checkAsync('all 54 pinned refusal envelopes retain their exact reason and declared safe details',async()=>{
  const directory=path.join(__dirname,'../contracts/plan-review/1.2.0/fixtures/refusals');
  const files=fs.readdirSync(directory).filter(file=>file.endsWith('.json'));
  assert.equal(files.length,54);
  const schema=JSON.parse(fs.readFileSync(path.join(directory,'../../refusal-envelope.schema.json'),'utf8'));
  const schemaReasons=Object.values(schema.$defs).flatMap(def=>typeof def.properties?.reason?.const==='string'?[def.properties.reason.const]:[]);
  assert.deepEqual(Object.keys(PLAN_REFUSAL_COPY).sort(),[...new Set(schemaReasons)].sort());
  for(const file of files){
   const body=JSON.parse(fs.readFileSync(path.join(directory,file),'utf8'));
   const refusal=await readRefusal(reply(body));
   assert.equal(refusal.reason,body.reason,file);
   assert.ok(Object.hasOwn(PLAN_REFUSAL_COPY,body.reason),file);
   for(const lang of ['en','ru','uz','uz-Cyrl']){
    state.lang=lang;
    const locale=JSON.parse(fs.readFileSync(path.join(__dirname,`../src/locales/${lang}.json`),'utf8'));
    assert.equal(planRefusalReasonText(body.reason,lang),locale[`planRefusal_${body.reason}`]);
    const html=renderToStaticMarkup(React.createElement(RefusalText,{refusal,showDiagnostics:false}));
    /* A presentation blocker with its language and state is stated as that
       language version and why (ASTRA-06), not as the generic "requested
       translation" sentence; every other envelope keeps its exact reason. */
    const statement=refusalStatement(body.reason,refusal.details,lang);
    assert.ok(html.includes(html$(statement)),`${file}: ${lang}`);
    /* A held-sentences blocker (PRESENTATION_TEXT_HELD: language + paths, decision 2) names its language version the same way. */
    if(!(refusal.details?.language&&(refusal.details?.state||Array.isArray(refusal.details?.paths))))assert.ok(statement.startsWith(planRefusalReasonText(body.reason,lang)),`${file}: ${lang}`);
   }
   for(const [key,value] of Object.entries(body.details ?? {})){
    if(['current_revision','reviewed_revision','status','episode_status','verdict','path','paths','finding_ids','codes','violations','loc','type','language','state'].includes(key))
     assert.equal(JSON.stringify(refusal.details?.[key]),JSON.stringify(value),`${file}: ${key}`);
   }
  }
 });
 finish();
})().catch(error=>{console.error(error);process.exitCode=1});
