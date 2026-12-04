import { expect, test } from '@playwright/test';

import { mockRehabApi, PLAN_JOB, planJob } from './fixtures/rehab-generation';

/* R10 GUARD (hermetic): the review screen's FIRST read of a job goes through
   the same identity/schema decoder as the poll. A body for another job, or one
   whose revision or plan body is malformed, is refused: no plan is shown and
   no decision is offered on it. */
for (const [name, body] of [
  ['another job', planJob({ job_id: 'someotherjob0001' })],
  ['a malformed revision', planJob({ edit_count: 'three' })],
  ['a plan body that is not an object', planJob({ result: ['not', 'a', 'plan'] })],
] as const) {
  test(`the first read of a job refuses ${name}`, async ({ page }) => {
    await mockRehabApi(page, { job: body as Record<string, unknown> });
    await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
    await expect(page.locator('main')).toBeVisible();
    await page.waitForLoadState('networkidle');
    await page.waitForTimeout(1500);
    await expect(page.getByTestId('plan-workspace')).toHaveCount(0);
    await expect(page.locator('[data-bar-action="approve"]')).toHaveCount(0);
  });
}

test('the first read of this job still opens its plan', async ({ page }) => {
  await mockRehabApi(page, { job: planJob() });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await expect(page.getByTestId('plan-workspace')).toBeVisible({ timeout: 30_000 });
});
