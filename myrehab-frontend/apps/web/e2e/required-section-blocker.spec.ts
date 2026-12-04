import { expect, test } from '@playwright/test';
import { PLAN_JOB, mockRehabApi, planJob } from './fixtures/rehab-generation';
import { syntheticPlanReview } from './fixtures/review-contract';

test('the blank-section blocker moves to the red flags section itself', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  const copied = structuredClone(planJob().result);
  const result = { ...copied, red_flags: [] as unknown[] };
  const review = syntheticPlanReview(result, { revision: 0 });
  review.readiness.blockers = [{ reason: 'REQUIRED_SECTION_BLANK', details: { paths: ['red_flags'] }, resolution: 'edit' }];
  review.readiness.approvable = false;
  const job = planJob({ result, review });
  await mockRehabApi(page, { job });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  const blocker = page.locator('[data-rail-blocker="REQUIRED_SECTION_BLANK"]').first();
  await blocker.click();
  const section = page.locator('#monitoring');
  await expect(section).toBeInViewport();
  await expect(page.locator('#plan-safety-bar')).not.toHaveJSProperty('open', true);
});
