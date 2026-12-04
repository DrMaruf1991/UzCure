import {expect,test} from '@playwright/test';
import {mockRehabApi,planJob,PLAN_JOB,PLAN_RESULT} from './fixtures/rehab-generation';
const candidate='https://staging.uzcure.com/media/exercise-videos/fixture/fixture.mp4';
const cancelCopy: Record<string, string> = {en:'Cancel',ru:'Отмена',uz:'Bekor qilish','uz-Cyrl':'Бекор қилиш'};
const copy={en:'Internal video awaits Doctor content review',ru:'Врачу нужно проверить соответствие внутреннего видео упражнению',uz:'Ichki videoning mashqqa mosligini shifokor tekshirishi kerak','uz-Cyrl':'Ички видеонинг машққа мослигини шифокор текшириши керак'};
for(const [lang,label] of Object.entries(copy)){
 test(`unreviewed registry video is only a preview candidate in ${lang}`,async({page})=>{
  await page.addInitScript(l=>{localStorage.setItem('myrehab_lang',l);localStorage.setItem('uzcure.lang',l);},lang);
  const result=structuredClone(PLAN_RESULT);
  Object.assign(result.phases[0].exercises[0],{video_url:'',has_video:false,media_state:'unavailable'});
  Object.assign(result.__meta.safety,{media_bindings:[{claim_path:'phases.0.exercises.0',media_state:'DOCTOR_MAY_ADD',preview_candidate_url:candidate,reason_code:'REGISTRY_MEDIA_CONTENT_REVIEW_REQUIRED'}]});
  await mockRehabApi(page,{job:planJob({result})});
  const mutations:string[]=[];page.on('request',r=>{if(r.method()==='POST')mutations.push(r.url());});
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);await page.getByTestId('plan-workspace').waitFor({timeout:60000});
  const row=page.locator('[data-exercise-path="phases.0.exercises.0"]');
  await expect(row.locator('[data-media-state="pending_review"]')).toHaveText(label);
  await expect(row.locator('[data-media-frame]')).toHaveCount(0);
  await expect(row.locator('[data-media-review-internal]')).toBeVisible();
  expect(mutations.filter(url=>url.includes('/media/'))).toEqual([]);
  let requested: Record<string, unknown> | undefined;
  await page.route('**/media/preview', async route => {
    requested = route.request().postDataJSON();
    await route.fulfill({status:422,contentType:'application/json',body:'{"detail":"unavailable"}'});
  });
  await row.locator('[data-media-review-internal]').click();
  await expect(row.locator('[data-media-error]')).toBeVisible();
  expect(requested).toMatchObject({source_url:candidate,exercise_path:'phases.0.exercises.0'});
  await expect(row.locator('[data-media-url-input]')).toHaveValue(candidate);
  expect(mutations.filter(url=>url.includes('/confirm'))).toEqual([]);
  await row.getByRole('button', {name: cancelCopy[lang], exact: true}).click();
  await row.locator('[data-media-add]').click();
  await expect(row.locator('[data-media-url-input]')).toHaveValue('');
 });
}
