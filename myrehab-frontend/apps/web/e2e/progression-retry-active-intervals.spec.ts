import { expect, test } from '@playwright/test';
import recordedRetry from './fixtures/recorded-retry-active-intervals.json';
import { mockRehabApi, planJob, PLAN_JOB } from './fixtures/rehab-generation';
import { expectProgression, localeBundle, row } from './support/progression';

test('recorded retry clock excludes doctor idle and counts nested repair only once', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { job: planJob({ ...recordedRetry, result: null }) });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  const en = localeBundle('en');
  /* Verification ran 07:04:32-07:07:00 and, after the doctor retried 39
     minutes later, 07:46:45-07:48:04: 3:47 of work, the idle gap excluded. */
  const condition = await expectProgression(page, (c) => c.outcome?.id, 'technical_failure');
  expect(row(condition, 'verify_complete_artifact').time).toMatchObject({ kind: 'measured', text: '3:47' });
  await expect(page.locator('[data-clinical-stage="verify_complete_artifact"] [data-phase-time]')).toHaveText('3:47');
  await expect(page.locator('[data-rg-clock] [data-rg-clock-label]')).toHaveText(en['prog.timeSinceRequest']);
  // Not retryable: no retry is offered.
  expect(condition.outcome?.action).not.toBe('retry');
  await expect(page.getByRole('button', { name: en['prog.action.retry'], exact: true })).toHaveCount(0);
});
