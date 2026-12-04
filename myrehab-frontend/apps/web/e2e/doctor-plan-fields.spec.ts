import { expect, test } from '@playwright/test';
import { PLAN_JOB, mockRehabApi, planJob } from './fixtures/rehab-generation';
import { syntheticPlanReview } from './fixtures/review-contract';

test('Doctor can correct diagnosis, exercise name and notes through the existing editors', async ({ page }) => {
  const job = planJob();
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { job: { ...job, review: syntheticPlanReview(job.result) } });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await expect(page.locator('[data-plan-edit-diagnosis]')).toBeVisible();
  await page.locator('[data-plan-edit-diagnosis]').click();
  const diagnosisForm = page.locator('[data-section-form="diagnosis"]');
  await expect(diagnosisForm.getByRole('textbox', { name: 'Diagnosis', exact: true })).toHaveValue(job.result.plan_metadata.diagnosis_short);
  await diagnosisForm.getByRole('button', { name: 'Cancel', exact: true }).click();
  await page.locator('[data-plan-nav="phases"]').click();
  await page.locator('[data-exercise-row]').first().locator('[data-exercise-menu]').click();
  await page.getByRole('menuitem', { name: 'Edit exercise', exact: true }).click();
  await expect(page.locator('[data-dose-form] input[name="name"]')).toBeVisible();
  await expect(page.locator('[data-dose-form] textarea[name="notes"]')).toBeVisible();
});
