import {expect,test} from '@playwright/test';
import {mockRehabApi,planJob,PLAN_JOB,PLAN_RESULT} from './fixtures/rehab-generation';
import capturedRepair from './fixtures/captured-repair-stage.json';
const minimal={plan_metadata:{patient_name:'Review fixture',start_date:'2026-10-01',total_duration_weeks:4},phases:[{phase_number:1,phase_name:'Review',exercises:[{name:'Exercise',sets:2,reps:5}]}],__meta:{}};
test('references retain links without endorsing an unverified exercise',async({page})=>{
 const exercise=PLAN_RESULT.phases[0].exercises[0];
 const result={...minimal,phases:[{phase_number:1,exercises:[{...exercise,evidence_source:'Refused-use source',evidence_level:'A',evidence_pmids:['39932103']},{...exercise,evidence_source:'Supported-use source',evidence_level:'B',evidence_pmids:['39932104']}]}],__meta:{artifact:{doctor_review_proposals:{'phases.0.exercises.0':{verified:false,verdict:'NOT_APPLICABLE'}}}}};
 await mockRehabApi(page,{job:planJob({result})});await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}#references`);
 const refused=page.locator('[data-reference]').filter({hasText:'Refused-use source'});await expect(refused).not.toContainText('Evidence A');await expect(refused).toContainText('Use in this plan requires Doctor review');
 await expect(page.locator('[data-reference]').filter({hasText:'Supported-use source'})).toContainText('Evidence B');await expect(page.locator('[data-references]').getByRole('link',{name:'39932103'})).toBeVisible();
});
test('draft explanation uses the localized producer detail',async({page})=>{
 const detail='Привязка к упражнению из реестра не сохранилась при исправлении. Проверьте назначение.';
 const result={...minimal,__meta:{exercise_provenance:[{phase_number:1,index:0,exercise_id:'REG-1'}],artifact:{exercise_drafts:{'phases.0.exercises.0':{registry_id:'REG-1',verdict:'UNSUPPORTED',reason:'repair:REGISTRY_BINDING_DROPPED',reason_detail:detail,withheld_fields:[]}}}}};
 await mockRehabApi(page,{job:planJob({result,output_language:'ru'})});await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
 await expect(page.locator('[data-exercise-draft]')).toContainText(detail);
});
test('actual captured repair status names repair without inventing clinical events',async({page})=>{
 // Captured Cyrl job 2026-10-01 09:17:05Z, patient identifiers removed.
 await mockRehabApi(page,{job:planJob({...capturedRepair,result:null})});await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
 await expect(page.locator('[data-progression-centre]')).toHaveText('Correcting what was rejected');
 await expect(page.locator('[data-clinical-stage="repair_rejected_artifact_paths"]')).toHaveCount(0);
});
test('localized finding detail carries the producer language without relabelling source quotes',async({page})=>{
 const detail='Проверьте продолжительность программы перед утверждением.';
 const result={...minimal,findings:[{finding_id:'language-fixture',code:'PROGRAM_DURATION_AWAITING_DOCTOR',detail,detail_language:'ru',subject:'Exact English source quote',subject_source:'case_history'}]};
 await mockRehabApi(page,{job:planJob({result,output_language:'ru'})});await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}#findings`);
 const disclosure=page.locator('[data-finding-detail]');await disclosure.locator('[data-disclosure-toggle]').click();await expect(disclosure.locator('[lang]')).toHaveAttribute('lang','ru');await expect(disclosure).toContainText(detail);
 await expect(page.locator('[data-finding-subject]')).toHaveText('Exact English source quote');
});
