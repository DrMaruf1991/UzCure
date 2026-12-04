import {expect,test,type Page} from '@playwright/test';
import {createHash} from 'node:crypto';
import {mockRehabApi,planJob,PLAN_JOB} from './fixtures/rehab-generation';
type Alert={alert:string;detail:string;finding_id?:string};
const identify=(row:Alert)=>({...row,finding_id:createHash('sha1').update(`${row.alert.trim()}\n${row.detail.trim()}`).digest('hex').slice(0,12)});
async function open(page:Page,lang:string){
 const original=identify({alert:'Recorded safety concern',detail:'Recorded clinician detail'});
 const result={plan_metadata:{patient_name:'Safety editor fixture',start_date:'2026-10-01',total_duration_weeks:4},phases:[{phase_number:1,exercises:[{name:'Recorded exercise',sets:2,reps:5}]}],safety_alerts:[original],__meta:{}};
 const state={job:planJob({result,escalation_level:null,escalation_reasons:[]}),posts:[] as Record<string,unknown>[]};
 await page.addInitScript(l=>{localStorage.setItem('myrehab_lang',l);localStorage.setItem('uzcure.lang',l);},lang);await mockRehabApi(page,{job:state.job});
 await page.route(`**/plans/jobs/${PLAN_JOB}`,r=>r.fulfill({status:200,contentType:'application/json',body:JSON.stringify(state.job)}));
 await page.route(`**/plans/jobs/${PLAN_JOB}/edit`,async r=>{const body=r.request().postDataJSON();state.posts.push(body);state.job={...state.job,edit_count:state.job.edit_count+1,result:{...body.edited_result,safety_alerts:body.edited_result.safety_alerts.map(identify)}};await r.fulfill({status:200,contentType:'application/json',body:JSON.stringify({job_id:PLAN_JOB,status:'succeeded',edit_count:state.job.edit_count})});});
 await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}#safety`,{waitUntil:'domcontentloaded'});await expect(page.getByTestId('plan-workspace')).toBeVisible();return {state,original};
}
for(const lang of ['en','ru','uz','uz-Cyrl'])test(`native safety alert Add Edit Delete retains review gates in ${lang}`,async({page})=>{
 const {state,original}=await open(page,lang);
 await expect(page.locator('[data-edit-add="safety-alerts"]')).toBeVisible();await expect(page.getByTestId('approve-activate')).toBeDisabled();
 await page.locator('[data-edit-add="safety-alerts"]').click();let form=page.locator('[data-section-form="safety-alerts"]');await form.locator('[name="alert"]').fill('QA audit — not clinical advice');await form.locator('[name="detail"]').fill('Temporary UI persistence test');await form.locator('button[type="submit"]').click();await expect(form).toHaveCount(0);
 expect(state.posts[0]).toHaveProperty('expected_edit_count',0);await page.reload({waitUntil:'domcontentloaded'});await expect(page.getByTestId('plan-workspace')).toBeVisible({timeout:60000});await expect(page.locator('[data-section-item="safety-alerts"]')).toHaveCount(2);expect(state.job.result.safety_alerts[0]).toEqual(original);const beforeId=state.job.result.safety_alerts[1].finding_id;
 await page.locator('[data-edit-toggle="safety-alerts"]').click();await page.locator('[data-section-item="safety-alerts"]').filter({hasText:'QA audit'}).locator('[data-edit-item]').click();form=page.locator('[data-section-form="safety-alerts"]');await form.locator('[name="detail"]').fill('Updated QA persistence test');await form.locator('button[type="submit"]').click();await expect(form).toHaveCount(0);await page.reload({waitUntil:'domcontentloaded'});await expect(page.getByTestId('plan-workspace')).toBeVisible({timeout:60000});
 await expect(page.getByTestId('plan-workspace')).toBeVisible({timeout:60000});await expect(page.locator('[data-section-item="safety-alerts"]').filter({hasText:'QA audit'})).toContainText('Updated QA persistence test');expect(state.job.result.safety_alerts[1].finding_id).not.toBe(beforeId);expect(state.job.result.safety_alerts[0]).toEqual(original);await expect(page.getByTestId('approve-activate')).toBeDisabled();
 await page.locator('[data-delete-toggle="safety-alerts"]').click();await page.locator('[data-section-item="safety-alerts"]').filter({hasText:'QA audit'}).locator('[data-delete-item]').click();const dialog=page.getByRole('dialog').filter({hasText:'QA audit'});await dialog.locator('[data-dialog-confirm]').click();await expect(page.locator('[data-section-item="safety-alerts"]')).toHaveCount(1);await page.reload({waitUntil:'domcontentloaded'});await expect(page.getByTestId('plan-workspace')).toBeVisible({timeout:60000});await expect(page.locator('[data-section-item="safety-alerts"]')).toHaveCount(1);expect(state.job.result.safety_alerts).toEqual([original]);expect(state.posts.map(p=>p.expected_edit_count)).toEqual([0,1,2]);await expect(page.getByTestId('approve-activate')).toBeDisabled();
});
test('approval stays blocked until the edited revision and new finding identities return',async({page})=>{
 const {state}=await open(page,'en');await page.getByTestId('finding-disposition-accept').first().check();await expect(page.getByTestId('approve-activate')).toBeEnabled();
 let release!:()=>void;const wait=new Promise<void>(resolve=>{release=resolve;});let readWaiting=false;
 await page.route(`**/plans/jobs/${PLAN_JOB}`,async r=>{if(state.job.edit_count>0){readWaiting=true;await wait;}await r.fulfill({status:200,contentType:'application/json',body:JSON.stringify(state.job)});});
 try{
  await page.locator('[data-edit-add="safety-alerts"]').click();const form=page.locator('[data-section-form="safety-alerts"]');await form.locator('[name="alert"]').fill('QA review pending');await form.locator('[name="detail"]').fill('QA server identity pending');await form.locator('button[type="submit"]').click();await expect(form).toHaveCount(0);await expect.poll(()=>readWaiting).toBe(true);await expect(page.getByTestId('approve-activate')).toBeDisabled();
 }finally{release();}
 await expect(page.locator('[data-safety-alerts] [data-finding]')).toHaveCount(2);await expect(page.getByTestId('approve-activate')).toBeDisabled();
});
async function addGoal(page:Page,text:string){await page.locator('[data-edit-add="goals"]').click();const form=page.locator('[data-section-form="goals"]');await form.locator('[name="text"]').fill(text);await form.locator('button[type="submit"]').click();await expect(form).toHaveCount(0);}
for(const response of ['failed','wrong-revision','missing-document'])test(`post-edit ${response} refresh cannot unlock approval`,async({page})=>{
 const {state}=await open(page,'en');await page.getByTestId('finding-disposition-accept').first().check();await expect(page.getByTestId('approve-activate')).toBeEnabled();
 await page.route(`**/plans/jobs/${PLAN_JOB}`,async r=>{if(!state.job.edit_count)return r.fallback();await r.fulfill({status:response==='failed'?503:200,contentType:'application/json',body:JSON.stringify(response==='missing-document'?{edit_count:state.job.edit_count}:response==='wrong-revision'?{...state.job,edit_count:0}:{})});});
 await addGoal(page,'QA saved goal');await expect(page.locator('#approve-blocked')).toBeVisible();await expect(page.getByTestId('approve-activate')).toBeDisabled();
});
test('rapid edits accept only the latest matching refresh and ignore an older response',async({page})=>{
 const {state}=await open(page,'en');await page.getByTestId('finding-disposition-accept').first().check();await expect(page.getByTestId('approve-activate')).toBeEnabled();
 let releaseFirst!:()=>void;const firstWait=new Promise<void>(resolve=>{releaseFirst=resolve;});let firstPending=false;
 await page.route(`**/plans/jobs/${PLAN_JOB}`,async r=>{const snapshot=structuredClone(state.job);if(snapshot.edit_count===1){firstPending=true;await firstWait;}await r.fulfill({status:200,contentType:'application/json',body:JSON.stringify(snapshot)});});
 try{await addGoal(page,'QA first goal');await expect.poll(()=>firstPending).toBe(true);await expect(page.getByTestId('approve-activate')).toBeDisabled();await addGoal(page,'QA second goal');await expect(page.getByTestId('approve-activate')).toBeEnabled();}finally{releaseFirst();}
 await expect(page.locator('[data-section-items="goals"]')).toContainText('QA second goal');await expect(page.locator('[data-decision-subject]')).toContainText('revision 2');expect(state.posts.map(p=>p.expected_edit_count)).toEqual([0,1]);await expect(page.getByTestId('approve-activate')).toBeEnabled();
});
test('editing acknowledged safety wording requires a decision on its new server identity',async({page})=>{
 const {state,original}=await open(page,'en');await page.getByTestId('finding-disposition-accept').first().check();await expect(page.getByTestId('approve-activate')).toBeEnabled();
 await page.locator('[data-edit-toggle="safety-alerts"]').click();await page.locator('[data-edit-item="safety-alerts"]').click();const form=page.locator('[data-section-form="safety-alerts"]');await form.locator('[name="detail"]').fill('Changed fixture detail');await form.locator('button[type="submit"]').click();await expect(form).toHaveCount(0);
 await expect.poll(()=>state.job.result.safety_alerts[0].finding_id).not.toBe(original.finding_id);await expect(page.locator(`[data-finding="${state.job.result.safety_alerts[0].finding_id}"]`)).toBeVisible();await expect(page.getByTestId('finding-disposition-accept').first()).not.toBeChecked();await expect(page.getByTestId('approve-activate')).toBeDisabled();
});
