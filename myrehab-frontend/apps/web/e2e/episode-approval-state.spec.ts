import {expect,test} from '@playwright/test';
import {mockRehabApi,planJob,PLAN_JOB} from './fixtures/rehab-generation';
const result={plan_metadata:{patient_name:'Episode patient',start_date:'2026-10-01',total_duration_weeks:4},phases:[{phase_number:1,phase_name:'Current exercise',duration:'4 weeks',exercises:[{name:'Recorded exercise',sets:2,reps:5}]}],__meta:{}};
const labels={en:'This plan belongs to a closed or historical generation episode. Review the current episode before approving.',ru:'Этот план относится к закрытому или предыдущему эпизоду генерации. Перед утверждением откройте текущий эпизод.',uz:'Bu reja yopilgan yoki oldingi yaratish epizodiga tegishli. Tasdiqlashdan oldin joriy epizodni koʻrib chiqing.','uz-Cyrl':'Бу режа ёпилган ёки олдинги яратиш эпизодига тегишли. Тасдиқлашдан олдин жорий эпизодни кўриб чиқинг.'};
for(const [lang,label]of Object.entries(labels))test(`historical succeeded episode blocks approval in ${lang}`,async({page})=>{
 await page.addInitScript(l=>{localStorage.setItem('myrehab_lang',l);localStorage.setItem('uzcure.lang',l);},lang);
 await mockRehabApi(page,{job:planJob({result,escalation_level:null,episode_status:'superseded'})});await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
 await expect(page.getByTestId('plan-workspace')).toBeVisible();await expect(page.locator('#approve-blocked-episode')).toContainText(label);await expect(page.getByTestId('approve-activate')).toBeDisabled();
});
for(const state of ['open',null,undefined])test(`current or legacy episode retains approval: ${String(state)}`,async({page})=>{
 await mockRehabApi(page,{job:planJob({result,escalation_level:null,episode_status:state})});await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
 await expect(page.locator('#approve-blocked-episode')).toHaveCount(0);await expect(page.getByTestId('approve-activate')).toBeEnabled();
});
test('approved accepted episode is not mislabelled historical',async({page})=>{
 await mockRehabApi(page,{job:planJob({result,status:'approved',episode_status:'accepted',delivered_at:'2026-10-01T10:00:00Z'})});await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
 await expect(page.getByTestId('plan-workspace')).toBeVisible();await expect(page.locator('#approve-blocked-episode')).toHaveCount(0);await expect(page.locator('main')).not.toContainText(labels.en);
});
