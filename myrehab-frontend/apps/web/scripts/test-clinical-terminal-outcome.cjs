const assert = require('node:assert/strict');
const { createLoader, runner } = require('./support/tsx-harness.cjs');
const { resolveOutcome } = createLoader().load('src/components/uz/progression-outcome.ts');
const {check,finish}=runner('clinical terminal truth');
/* The persisted outcome vocabulary (engine 79d4fce, contract 9426b30). */
check('saved technical draft is not a completed plan',()=>assert.equal(resolveOutcome({status:'succeeded',outcome:'stopped_technical',result:{phases:[]}}).id,'technical_failure'));
check('a draft_incomplete is a saved draft to complete, never ready',()=>assert.equal(resolveOutcome({status:'succeeded',outcome:'draft_incomplete',result:{}}).id,'plan_incomplete'));
check('only completed_four_language is a plan ready',()=>assert.equal(resolveOutcome({status:'succeeded',outcome:'completed_four_language',result:{}}).id,'plan_ready'));
check('a clinician hold is read from the status (the outcome is null while held)',()=>assert.equal(resolveOutcome({status:'needs_clinician_input',outcome:null,result:{}}).id,'clinical_review_required'));
check('the retired vocabulary is refused by the job decoder',()=>{
 const {readJobRecord}=createLoader().load('src/lib/job-contract.ts');
 for(const outcome of ['completed','technical_stop','clinical_question','held']) assert.equal(readJobRecord({job_id:'j',status:'succeeded',progress_step:'done',outcome},'j'),null,outcome);
 for(const outcome of ['completed_four_language','draft_incomplete','stopped_technical',null]) assert.ok(readJobRecord({job_id:'j',status:'succeeded',progress_step:'done',outcome},'j'),String(outcome));
});
const {readClinicalStages}=createLoader().load('src/components/uz/clinical-progress-stages.ts');
check('stopped durable stage survives decoding without becoming done',()=>{
 const stages=readClinicalStages([{id:'assess_patient_context',state:'stopped',started_at:'2026-01-01T00:00:00Z',completed_at:'2026-01-01T00:00:01Z'}]);
 assert.equal(stages[0].state,'stopped');
 assert.equal(stages.some(stage=>stage.state==='done'),false);
});
const fs=require('node:fs'),path=require('node:path');
check('AI consent refusal removed while doctor approval remains',()=>{
 for(const file of ['lib/refusal.tsx','lib/plan-failures.ts','components/uz/progression-outcome.ts']) assert.ok(!fs.readFileSync(path.join(__dirname,'../src',file),'utf8').includes('AI_CONSENT_MISSING'));
 assert.ok(fs.readFileSync(path.join(__dirname,'../src/components/doctor-plan-review-gate.tsx'),'utf8').includes('readActivationReceipt'));
});
check('a stage the run stopped in makes its phase stopped, never done (e27743e8)',()=>{
 const {clinicalPhaseStates}=createLoader().load('src/components/uz/clinical-progress-stages.ts');
 const ids=['prepare_case','assess_patient_context','check_readiness','match_exercises','retrieve_evidence','author_grounded_rehabilitation_plan','validate_prescriptions','verify_complete_artifact','bind_demonstrations','prepare_review'];
 const state={prepare_case:'done',assess_patient_context:'stopped',prepare_review:'done'};
 const stages=readClinicalStages(ids.map(id=>({id,state:state[id]||'pending',started_at:null,completed_at:null})));
 assert.ok(stages);
 assert.equal(clinicalPhaseStates(stages).understanding,'stopped');
});
check('explicit unknown clinical outcome cannot be called ready',()=>assert.equal(resolveOutcome({status:'succeeded',outcome:null,result:{}}).id,'plan_incomplete'));
finish();
