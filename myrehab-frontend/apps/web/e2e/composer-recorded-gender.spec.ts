import {test,expect,type Page} from '@playwright/test';
import {API_GLOB} from './support/local-api';
const CASE=Array(30).fill('fixture').join(' ');
async function setup(page:Page,recorded:string|null='female',draft?:string,locale='en'){
 await page.addInitScript(locale=>localStorage.setItem('uzcure.lang',locale),locale);
 await page.route(API_GLOB,async route=>{const p=new URL(route.request().url()).pathname.replace(/^\/api/,'');const json=(x:unknown)=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(x)});
 if(p==='/auth/session-context')return json({role:'doctor',user_id:1,current_clinic_slug:'qa',workspace_read_only:false});
 if(p==='/doctor-patient/my')return json([{patient_id:42,name:'Fixture A',gender_as_recorded:recorded},{patient_id:43,name:'Fixture B',gender_as_recorded:'male'}]);
 if(p==='/plans/jobs')return json({items:[]});
 return route.fulfill({status:404,body:'{}'});
 });
 if(draft!==undefined)await page.addInitScript(({draft,history})=>sessionStorage.setItem('uzcure.intakeDraft',JSON.stringify({patientId:42,scope:'1:qa',history,gender:draft,language:'en'})),{draft,history:CASE});
 await page.goto('/dashboard/composer?patient_id=42',{waitUntil:'domcontentloaded'});
 await page.locator('#composer-sex').waitFor();
}
test('recorded female value is visible before any clinician selection',async({page})=>{
 await setup(page);await expect(page.locator('#composer-sex')).toHaveText('Female');
});

for (const [locale, female] of [['en','Female'],['ru','Женский'],['uz','Ayol'],['uz-Cyrl','Аёл']]) {
 test(`recorded choice is localized: ${locale}`,async({page})=>{
  await setup(page,'female',undefined,locale);
  await expect(page.locator('#composer-sex')).toHaveText(female);
 });
}
test('unknown recorded identity is retained visibly without assigning a binary value',async({page})=>{
 await setup(page,'nonbinary');
 await expect(page.locator('#composer-sex')).toHaveText('Not specified');
 await expect(page.locator('[data-recorded-gender]')).toContainText('nonbinary');
});
test('missing record stays unspecified',async({page})=>{
 await setup(page,null);await expect(page.locator('#composer-sex')).toHaveText('Not specified');
});
for(const choice of ['', 'male']) test(`restored explicit draft choice wins over roster: ${choice||'unspecified'}`,async({page})=>{
 await setup(page,'female',choice);
 await expect(page.locator('#composer-sex')).toHaveText(choice==='male'?'Male':'Not specified');
});
test('Doctor override survives refresh and cannot leak to a different patient',async({page})=>{
 await setup(page,'female');
 await page.locator('#composer-sex').click();await page.getByRole('option',{name:'Not specified',exact:true}).click();
 await page.locator('#composer-history').fill(CASE);
 await expect.poll(()=>page.evaluate(()=>JSON.parse(sessionStorage.getItem('uzcure.intakeDraft')||'{}').gender)).toBe('');
 await page.reload({waitUntil:'domcontentloaded'});
 await expect(page.locator('#composer-sex')).toHaveText('Not specified');
 await page.getByRole('combobox',{name:'Search by patient name or ID'}).fill('43');
 await expect(page.locator('#composer-sex')).toHaveText('Male');
 await expect(page.locator('#composer-history')).toHaveValue('');
});

test('record default is not an unsent Doctor edit and does not block original-case recovery',async({page})=>{
 const {mockRehabApi,failedJob,PATIENT_ID,RUN_JOB}=await import('./fixtures/rehab-generation');
 await mockRehabApi(page,{job:{...failedJob(),job_id:RUN_JOB,patient_id:PATIENT_ID,outcome_kind:'technical',retryable:false,output_language:'en'}});
 await page.route('**/doctor-patient/my',route=>route.fulfill({json:[{patient_id:PATIENT_ID,name:'Fixture patient',gender_as_recorded:'female'}]}));
 await page.route('**/case-input?*',route=>route.fulfill({json:{job_id:RUN_JOB,patient_id:PATIENT_ID,case_history_text:CASE,patient_gender:'male',output_language:'en',attachments_require_review:false}}));
 await page.goto(`/dashboard/composer?patient_id=${PATIENT_ID}&source_job_id=${RUN_JOB}`,{waitUntil:'domcontentloaded'});
 await expect(page.locator('#composer-history')).toHaveValue(CASE);
 await expect(page.locator('#composer-sex')).toHaveText('Male');
});
