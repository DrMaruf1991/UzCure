import { expect, test } from '@playwright/test';
import { PLAN_JOB, mockRehabApi, planJob } from './fixtures/rehab-generation';
import { syntheticPlanReview } from './fixtures/review-contract';

test('Doctor URL preview sends explicit rights without an extra approval workflow', async ({ page }) => {
  const job = planJob();
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { job: { ...job, review: syntheticPlanReview(job.result) } });
  const requests: Record<string, unknown>[] = [];
  await page.route('**/plans/jobs/*/media/preview', async route => {
    requests.push(route.request().postDataJSON());
    await route.fulfill({ status: 422, contentType: 'application/json', body: JSON.stringify({
      media_status: 'doctor_url_quarantined', quarantine_reason: 'source_not_permitted',
    }) });
  });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await page.locator('[data-plan-nav="phases"], [data-plan-nav="rehab"]').click();
  const row = page.locator('[data-exercise-row]').first();
  await row.locator('[data-media-add]').click();
  await page.locator('[data-media-url-input]').fill('https://video.example.invalid/doctor-selected.mp4');
  const rights = page.locator('[data-media-rights]');
  await expect(rights).toBeVisible();
  await rights.getByRole('combobox', { name: 'Rights for this video', exact: true }).click();
  await page.getByRole('option', { name: 'Permission from the creator', exact: true }).click();
  await rights.getByLabel('Licence or permission reference').fill('Written permission reference 2026-10-13');
  await rights.getByLabel('Attribution').fill('Synthetic creator');
  await rights.getByRole('checkbox', { name: 'I have permission to store this video and show it to this patient.', exact: true }).check();
  await page.getByRole('button', { name: 'Preview', exact: true }).click();
  await expect.poll(() => requests.length).toBe(1);
  expect(requests[0]).toMatchObject({ attestation: { licence_basis: 'creator_permission',
    licence_reference: 'Written permission reference 2026-10-13', attribution: 'Synthetic creator', patient_display_permitted: true } });
  await expect(page.locator('[data-media-viewer]')).toContainText('Recorded source rights do not permit this use');
});
