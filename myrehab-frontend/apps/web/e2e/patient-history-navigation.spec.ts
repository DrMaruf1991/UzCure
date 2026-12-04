import { expect, test } from '@playwright/test';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { mockRehabApi, SESSION } from './fixtures/rehab-generation';
import en from '../src/locales/en.json';
import ru from '../src/locales/ru.json';
import uz from '../src/locales/uz.json';
import cyrl from '../src/locales/uz-Cyrl.json';
const dictionaries = {en,ru,uz,'uz-Cyrl':cyrl};
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
// Backend route-generated batch-1 patient responses, consumed unchanged.
const fixture = (name: string) => JSON.parse(readFileSync(resolve(process.cwd(), 'contracts/plan-review/1.2.0/fixtures/patient', name + '.json'), 'utf8'));
const historyResponse = fixture('plan-history-expired');
const documentsResponse = fixture('documents-list-with-expired');
const taskRefusals = fixture('task-actions-on-expired-plan');
const history = historyResponse.body.plan;
// No current-detail fixture was supplied: this response is explicitly synthetic
// and only exercises navigation away from the exact historical record.
const current = {...history,plan_id:history.superseded_by_plan_id,status:'delivered',is_current_version:true,superseded_by_plan_id:null,condition_name:'Synthetic current plan'};
for (const lang of ['en','ru','uz','uz-Cyrl'] as const) {
 test(`history back and forward preserve URL plan identity (${lang})`,async ({page})=>{
  await page.addInitScript(l=>localStorage.setItem('myrehab_lang',l),lang);
  await mockRehabApi(page);
  await page.route('**/auth/session-context',route=>route.fulfill({json:{...SESSION,role:'patient'}}));
  await page.route('**/auth/me',route=>route.fulfill({json:{id:SESSION.user_id,role:'patient',full_name:'Synthetic patient'}}));
  await page.route('**/patient/documents',route=>route.fulfill({status:documentsResponse.status_code,json:documentsResponse.body}));
  await page.route('**/patient/documents/summary',route=>route.fulfill({json:{total_documents:2,plans:2,lab_results:0,medications:0,uploaded_files:0,unread_count:0}}));
  const writes:string[]=[];
  page.on('request',request=>{if(request.method()==='POST') writes.push(request.url());});
  for(const action of ['start','complete']) {
   await page.route('**/tasks/*/'+action,route=>route.fulfill({status:taskRefusals[action].status_code,json:taskRefusals[action].body}));
  }
  await page.route('**/plans/my/current**',route=>route.fulfill(new URL(route.request().url()).searchParams.get('plan_id')===String(history.plan_id) ? {status:historyResponse.status_code,json:historyResponse.body} : {json:{plan:current,status:'delivered'}}));
  await page.route('**/plans/*/delivery**',route=>{
   return route.fulfill({json:{plan_id:current.plan_id,status:'delivered',acknowledged_at:null}});
  });
  await page.goto(`${basePath}/dashboard/patient-documents`);
  const open = page.locator(`main a[href$="/dashboard/patient-plan?plan=${history.plan_id}"]`);
  await expect(open).toBeVisible();await open.click();
  await expect(page.locator('[data-plan-history]')).toBeVisible();
  await expect(page.locator('[data-plan-history]')).toContainText(dictionaries[lang].ptPlanHistoryTitle);
  await expect(page.locator('main')).toContainText(history.condition_name);
  await expect(page.locator('main')).toContainText(history.exercises[0].name);
  await expect(page.locator('[data-delivery-status]')).toHaveCount(0);
  await expect(page.locator('#plan-start-date')).toHaveCount(0);
  expect(writes).toEqual([]);
  await page.locator(`[data-current-plan-id="${history.superseded_by_plan_id}"]`).click();
  await expect(page.locator('[data-plan-history]')).toHaveCount(0);
  await expect(page.locator('main')).toContainText('Synthetic current plan');
  await expect(page.locator('#plan-start-date')).toBeVisible();
  expect(writes.every(url=>url.includes(`/plans/${current.plan_id}/`))).toBe(true);
  const writesBeforeBack = writes.length;
  await page.goBack();
  await expect(page).toHaveURL(url=>url.searchParams.get('plan')===String(history.plan_id));
  await expect(page.locator('[data-plan-history]')).toBeVisible();
  await expect(page.locator('[data-testid="patient-plan"]')).toHaveAttribute('data-plan-id',String(history.plan_id));
  await expect(page.locator('#plan-start-date')).toHaveCount(0);
  expect(writes.length).toBe(writesBeforeBack);
  await page.goForward();
  await expect(page).toHaveURL(url=>url.searchParams.get('plan')===String(current.plan_id));
  await expect(page.locator('[data-testid="patient-plan"]')).toHaveAttribute('data-plan-id',String(current.plan_id));
  await expect(page.locator('#plan-start-date')).toBeVisible();
 });
}
