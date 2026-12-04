import { expect, test } from '@playwright/test';
import emptyDiet from './fixtures/recorded-empty-diet.json';
import { mockRehabApi, planJob, PLAN_JOB, PLAN_RESULT } from './fixtures/rehab-generation';

test('a recorded empty diet says it is empty, and links to nothing that was removed', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('uzcure.lang', 'uz'));
  await mockRehabApi(page, { job: planJob({ output_language: emptyDiet.output_language, result: { ...PLAN_RESULT, diet_plan: emptyDiet.diet_plan, omitted_sections: emptyDiet.omitted_sections } }) });
  const writes: string[] = [];
  page.on('request', request => { if (!['GET','HEAD','OPTIONS'].includes(request.method())) writes.push(request.url()); });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  const unavailable = page.locator('#diet [data-section-availability="unavailable"]');
  await expect(unavailable).toBeVisible();
  await expect(unavailable.getByRole('button', { name: /.+/ })).toHaveCount(0);
  await expect(page.locator('#plan-omitted')).toHaveCount(0);
  expect(writes).toEqual([]);
});
test('recorded nutrition content stays visible without an empty state', async ({ page }) => {
  await mockRehabApi(page, { job: planJob() });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await expect(page.locator('#diet')).toContainText(PLAN_RESULT.diet_plan.additional_recommendations[0]);
  await expect(page.locator('#diet [data-section-availability]')).toHaveCount(0);
});
