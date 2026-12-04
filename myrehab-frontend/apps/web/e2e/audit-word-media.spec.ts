import {expect,test} from '@playwright/test';
import {mockRehabApi,planJob,PLAN_JOB,PLAN_RESULT,PATIENT_ID} from './fixtures/rehab-generation';
const locales={en:['Doctor-added video','Add at least 20 words of case history.'],ru:['Видео добавлено врачом','Добавьте не менее 20 слов истории случая.'],uz:['Shifokor qoʻshgan video','Holat tarixini kamida 20 soʻz bilan kiriting.'],'uz-Cyrl':['Шифокор қўшган видео','Ҳолат тарихини камида 20 сўз билан киритинг.']};
for(const [lang,copy]of Object.entries(locales)){
 test(`Python Unicode word boundaries and localized server refusal in ${lang}`,async({page})=>{
  await page.addInitScript(l=>{localStorage.setItem('myrehab_lang',l);localStorage.setItem('uzcure.lang',l);},lang);
  await mockRehabApi(page);await page.goto(`/dashboard/composer?patient_id=${PATIENT_ID}`);
  for(const cp of [0xfeff,0x1c,0x1d,0x1e,0x1f,0x85]){
   const input=Array(20).fill('rehabilitation').join(String.fromCodePoint(cp));
   await page.locator('#composer-history').fill(input);
   await expect(page.getByTestId('composer-word-counter')).toContainText(`${cp===0xfeff?1:20} / 900`);
   if(cp===0xfeff)await expect(page.getByTestId('composer-generate')).toBeDisabled();else await expect(page.getByTestId('composer-generate')).toBeEnabled();
   await expect(page.locator('#composer-history')).toHaveValue(input);
  }
  await page.route('**/api/plans/jobs',r=>r.request().method()==='POST'?r.fulfill({status:422,contentType:'application/json',body:JSON.stringify({success:false,error:{code:'VALIDATION_ERROR',message:'Request validation failed',details:[{field:'body -> case_history_text',type:'value_error',message:'Value error, CASE_HISTORY_TOO_SHORT: the case history has 1 words; at least 20 are required'}]}})}):r.fallback());
  await page.locator('#composer-history').fill(Array(20).fill('rehabilitation').join(' '));await page.getByTestId('composer-generate').click();await expect(page.locator('main')).toContainText(copy[1]);
 });
 test(`doctor media source remains distinct from registry in ${lang}`,async({page})=>{
  await page.addInitScript(l=>{localStorage.setItem('myrehab_lang',l);localStorage.setItem('uzcure.lang',l);},lang);
  const ex=PLAN_RESULT.phases[0].exercises[0];const result={...PLAN_RESULT,phases:[{...PLAN_RESULT.phases[0],exercises:[{...ex,video_url:`https://api-staging.uzcure.com/api/plans/jobs/${PLAN_JOB}/media/fixture-asset/content`,video_source:'doctor_confirmed',media_asset_id:'fixture-asset',has_video:true,media_state:'available'},{...ex,name:'Registry comparison',video_url:'https://example.org/internal.mp4',has_video:true,media_state:'available'}]}]};
  await mockRehabApi(page,{job:planJob({result})});await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await expect(page.locator('[data-exercise-path="phases.0.exercises.0"] [data-media-state="available"]')).toHaveText(copy[0]);
  await expect(page.locator('[data-exercise-path="phases.0.exercises.1"] [data-media-state="available"]')).not.toHaveText(copy[0]);
 });
}
test('removing a Doctor video clears its exercise binding fields',async({page})=>{
 const result=structuredClone(PLAN_RESULT);Object.assign(result.phases[0].exercises[0],{video_url:`https://api-staging.uzcure.com/api/plans/jobs/${PLAN_JOB}/media/fixture-asset/content`,video_source:'doctor_confirmed',media_asset_id:'fixture-asset',has_video:true,media_state:'available'});
 await mockRehabApi(page,{job:planJob({result})});let submitted: { edited_result: { phases: Array<{exercises: Array<Record<string, unknown>>}> } } | undefined;
 await page.route(`**/plans/jobs/${PLAN_JOB}/edit`,async r=>{submitted=r.request().postDataJSON();await r.fulfill({status:200,contentType:'application/json',body:JSON.stringify({job_id:PLAN_JOB,edit_count:1,status:'succeeded'})});});
 await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);await page.locator('[data-exercise-path="phases.0.exercises.0"] [data-media-remove]').click();await page.getByRole('dialog').getByRole('button',{name:'Remove video',exact:true}).click();
 await expect.poll(()=>submitted).toBeTruthy();const ex=submitted!.edited_result.phases[0].exercises[0];expect(ex.video_url).toBe('');expect(ex.has_video).toBe(false);expect(ex).not.toHaveProperty('video_source');expect(ex).not.toHaveProperty('media_asset_id');
});
