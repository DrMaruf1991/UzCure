import { expect, test } from '@playwright/test';
import { mockRehabApi, planJob, PLAN_RESULT, PLAN_JOB } from './fixtures/rehab-generation';
import { syntheticPlanReview } from './fixtures/review-contract';
import en from '../src/locales/en.json';
import ru from '../src/locales/ru.json';
import uz from '../src/locales/uz.json';
import cyrl from '../src/locales/uz-Cyrl.json';
const copyByLocale = { en, ru, uz, 'uz-Cyrl': cyrl };
for (const language of ['en','ru','uz','uz-Cyrl'] as const) test(`numeric editor links ranges and recovers ${language}`, async ({page}) => {
  await page.addInitScript(lang=>localStorage.setItem('uzcure.lang',lang),language);
  await mockRehabApi(page, { job: planJob({ review: syntheticPlanReview(PLAN_RESULT) }) });
  const requests: unknown[]=[];
  await page.route(`**/plans/jobs/${PLAN_JOB}/edit`,async route=>{requests.push(route.request().postDataJSON());await route.fulfill({status:409,contentType:'application/json',body:JSON.stringify({detail:'Revision conflict'})});});
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await page.getByTestId('plan-workspace').waitFor();
  /* b74f85c0: a plan without a presentation master names the language of the first edit explicitly
     (lib/plan-presentation.ts masterEditFields); the editor never infers it. */
  const editedLanguage=language.toLowerCase();await page.getByRole('combobox', { name: copyByLocale[language].planInitialEditLanguage, exact: true }).selectOption(editedLanguage);
  await page.locator('[data-plan-nav="phases"]').click();
  const row=page.locator('[data-exercise-row]').first();/* e1498120: the editor opens from the row's one action menu */await row.locator('[data-exercise-menu]').click();await page.getByRole('menuitem', { name: copyByLocale[language].planEditExercise, exact: true }).click();const form=row.locator('[data-dose-form]');
  await form.locator('[name="sets"]').fill('51');await form.locator('[name="rest_seconds"]').fill('601');await form.locator('[name="days_per_week"]').fill('0');await form.locator('[name="days_per_week"]').press('Enter');
  await expect(form.locator('[name="sets"]')).toBeFocused();expect(requests).toHaveLength(0);
  for(const field of ['sets','rest_seconds','days_per_week']){const input=form.locator(`[name="${field}"]`);await expect(input).toHaveAttribute('aria-invalid','true');const ids=(await input.getAttribute('aria-describedby'))!.split(' ');for(const id of ids)expect(await page.locator(`[id="${id}"]`).innerText()).not.toBe('');}
  await form.locator('[name="sets"]').fill('2.5');await form.locator('[type="submit"]').click();expect(requests).toHaveLength(0);
  await form.locator('[name="sets"]').fill('1e1');await form.locator('[type="submit"]').click();expect(requests).toHaveLength(0);
  await form.locator('[name="sets"]').fill('');await form.locator('[name="rest_seconds"]').fill('600');await form.locator('[name="days_per_week"]').fill('7');await expect(form.locator('[aria-invalid="true"]')).toHaveCount(0);
  await form.locator('[type="submit"]').click();await expect.poll(()=>requests.length).toBe(1);expect((requests[0] as {edited_language?:string}).edited_language).toBe(editedLanguage);
  await expect(form).toBeVisible();await expect(form.locator('[name="sets"]')).toHaveValue('');await expect(form.locator('[name="days_per_week"]')).toHaveValue('7');
  const wide=await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1);expect(wide).toBe(false);
});
