import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { clinicalPhaseTimings } from '../src/components/uz/clinical-progress-stages.ts';
import { withheldFromField, withheldReasonLabel } from '../src/lib/withheld-reason-label.ts';
const fixture=JSON.parse(readFileSync(new URL('../e2e/fixtures/recorded-progress-retrieval-clock.json',import.meta.url),'utf8').replace(/^\uFEFF/,''));
const strings=JSON.parse(readFileSync(new URL('../src/locales/en.json',import.meta.url),'utf8'));
const t=(key,fallback)=>strings[key]??fallback;
const timing=(stages=fixture.clinical_stages,end=fixture.completed_at,running=false)=>clinicalPhaseTimings(stages,end,running);
assert.ok(Math.abs(timing().find(x=>x.phase==='constructing').seconds-139.076299)<.001);
assert.equal(timing(null).find(x=>x.phase==='constructing').seconds,null);
const invalid=structuredClone(fixture.clinical_stages);invalid.find(x=>x.id==='retrieve_evidence').completed_at=null;
assert.equal(timing(invalid).find(x=>x.phase==='constructing').seconds,null);
const nested=structuredClone(fixture.clinical_stages);nested.push({id:'repair_rejected_artifact_paths',state:'done',started_at:'2026-09-24T07:05:00Z',completed_at:'2026-09-24T07:05:10Z'});
assert.equal(timing(nested).find(x=>x.phase==='verifying').seconds,timing().find(x=>x.phase==='verifying').seconds);
assert.equal(timing(fixture.clinical_stages,null,false).find(x=>x.phase==='verifying').seconds,null);
assert.equal(timing(fixture.clinical_stages,null,true).find(x=>x.phase==='verifying').seconds,0);
assert.equal(timing(fixture.clinical_stages,null,true).find(x=>x.phase==='verifying').runningSince,'2026-09-24T07:04:32.026Z');
const cases=[
 ['phases.1.exercises.0.instructions','Phase 2 · Exercise 1 · Instructions'],
 ['phases[1].exercises[0].dose_applicability.sets.state','Phase 2 · Exercise 1 · Dose applicability · Sets · State'],
 ['diet_plan.recommended_foods.2.examples','Nutrition · Recommended foods · 3 · Examples'],
 ['medication_schedule.1.dose_times.0','Medication schedule · 2 · Dose times · 1'],
 ['unknown_extension.0.new_detail','Unknown extension · 1 · New detail'],
 ['constructor.prototype','Constructor · Prototype'],
];
for(const [path,label] of cases)assert.equal(withheldReasonLabel('Withheld after verification: '+path,t),label+' was withheld after verification (original draft).');
for(const text of ['Actual clinical prose.','Withheld after verification: phases.0 — extra clinical text','Withheld after verification: <script>'])assert.equal(withheldReasonLabel(text,t),null);
// A withholding recorded against a field the plan no longer has names no place on the plan screen.
const retired=JSON.parse(readFileSync(new URL('../src/lib/retired-plan-fields.json',import.meta.url),'utf8'));
for(const path of ['monitoring_parameters.0.patient_action','doctor_notes.1','pre_clearance_criteria','emergency_stop_criteria.2','emergency_action'])assert.equal(withheldFromField('Withheld after verification: '+path,retired),true,path);
for(const path of ['phases.0.goal','safety_alerts.0','medication_schedule.1.dose'])assert.equal(withheldFromField('Withheld after verification: '+path,retired),false,path);
assert.equal(withheldFromField('Actual clinical prose about emergency_action.',retired),false);
console.log('24 clinical-wall timing, generic withheld-path and retired-field checks passed');
