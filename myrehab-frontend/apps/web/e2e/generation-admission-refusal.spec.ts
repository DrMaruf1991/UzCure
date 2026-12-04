import {expect,test} from '@playwright/test';
import {mockRehabApi,PATIENT_ID} from './fixtures/rehab-generation';
import en from '../src/locales/en.json';
import ru from '../src/locales/ru.json';
import uz from '../src/locales/uz.json';
import cyrl from '../src/locales/uz-Cyrl.json';
for(const [lang,corpus] of Object.entries({en,ru,uz,'uz-Cyrl':cyrl})){
 for(const code of ['GENERATION_QUEUE_FULL','GENERATION_CAPACITY_NOT_CONFIGURED'] as const){
  test(`${code} preserves exact case and retry intent in ${lang}`,async({page})=>{
   await page.addInitScript(l=>{localStorage.setItem('myrehab_lang',l);localStorage.setItem('uzcure.lang',l);},lang);
   await mockRehabApi(page);
   const posts:Array<{key:string|undefined;body:unknown}>=[];
   await page.route('**/api/plans/jobs',r=>{
    if(r.request().method()!=='POST')return r.fallback();
    posts.push({key:r.request().headers()['idempotency-key'],body:r.request().postDataJSON()});
    return r.fulfill({status:503,headers:{'Retry-After':'1','Access-Control-Expose-Headers':'Retry-After'},contentType:'application/json',body:JSON.stringify({success:false,error:{code,message:'Server technical refusal',details:[],request_id:'fixture'}})});
   });
   await page.goto(`/dashboard/composer?patient_id=${PATIENT_ID}`);
   const history=Array(25).fill('Case history preserved exactly').join(' ');
   await page.locator('#composer-history').fill(history);await page.getByTestId('composer-generate').click();
   await expect(page.locator('main')).toContainText(corpus[`refusal.${code}`]);
   await expect(page.locator('main')).toContainText(corpus['refusal.RETRY_AFTER_SECONDS'].replace('{seconds}','1'));
   await expect(page.locator('#composer-history')).toHaveValue(history);
   await expect(page.getByTestId('plan-workspace')).toHaveCount(0);
   expect(page.url()).not.toContain('job_id=');
   await page.waitForTimeout(1100);expect(posts).toHaveLength(1);
   await page.getByTestId('composer-generate').click();await expect.poll(()=>posts.length).toBe(2);
   expect(posts[0].key).toBeTruthy();expect(posts[1]).toEqual(posts[0]);
   await expect(page.locator('#composer-history')).toHaveValue(history);
  });
 }
}
/* A doctor whose previous run for this patient ended while a provider request
   may still be in flight is refused with 409 CANDIDATE_DISPATCH_UNRESOLVED and
   Retry-After (backend unresolved_dispatch). The screen names that hold and the
   wait, not the generic conflict sentence; a structured 409 the screen has no
   sentence for still reads as CONFLICT, never as the generic sentence. */
for(const [lang,corpus] of Object.entries({en,ru,uz,'uz-Cyrl':cyrl})){
 for(const [code,expected,wait] of [
  ['CANDIDATE_DISPATCH_UNRESOLVED','refusal.CANDIDATE_DISPATCH_UNRESOLVED','61'],
  ['SUBMISSION_INTENT_CONFLICT','refusal.CONFLICT',null],
 ] as const){
  test(`409 ${code} reads as its own sentence in ${lang}`,async({page})=>{
   await page.addInitScript(l=>{localStorage.setItem('myrehab_lang',l);localStorage.setItem('uzcure.lang',l);},lang);
   await mockRehabApi(page);
   await page.route('**/api/plans/jobs',r=>{
    if(r.request().method()!=='POST')return r.fallback();
    return r.fulfill({status:409,headers:{'Retry-After':'61','Access-Control-Expose-Headers':'Retry-After'},contentType:'application/json',body:JSON.stringify({success:false,error:{code,message:'Server technical refusal',details:[],request_id:'fixture'}})});
   });
   await page.goto(`/dashboard/composer?patient_id=${PATIENT_ID}`);
   const history=Array(25).fill('Case history preserved exactly').join(' ');
   await page.locator('#composer-history').fill(history);await page.getByTestId('composer-generate').click();
   const sentence=(corpus as Record<string,string>)[expected];
   expect(sentence,`${expected} exists in ${lang}`).toBeTruthy();
   await expect(page.locator('main')).toContainText(sentence);
   const waitSentence=corpus['refusal.RETRY_AFTER_SECONDS'].replace('{seconds}','61');
   if(wait)await expect(page.locator('main')).toContainText(waitSentence);
   else await expect(page.locator('main')).not.toContainText(waitSentence);
   await expect(page.locator('main')).not.toContainText(corpus['refusal.generic']);
   await expect(page.locator('#composer-history')).toHaveValue(history);
   await expect(page.getByTestId('plan-workspace')).toHaveCount(0);
  });
 }
}
