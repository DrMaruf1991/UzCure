import { expect, test } from '@playwright/test';
import { PLAN_JOB, mockRehabApi, planJob } from './fixtures/rehab-generation';
import { syntheticPlanReview } from './fixtures/review-contract';
import AxeBuilder from '@axe-core/playwright';
import acuteReview from '../contracts/plan-review/1.2.0/fixtures/jobs/acute_review_open.json';

// Real React screen with synthetic HTTP fixtures. These tests establish UI
// behavior, not deployed clinical equivalence or backend mutation safety.
const locales = ['en', 'ru', 'uz', 'uz-Cyrl'] as const;
const viewports = [[2560, 1440], [1920, 1080], [1600, 900], [1536, 864], [1440, 900], [1366, 768], [1280, 800], [1280, 720]] as const;

for (const locale of locales) for (const [width, height] of viewports) {
  test(`one compact doctor workspace ${locale} ${width}x${height}`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height });
    await page.addInitScript(value => localStorage.setItem('myrehab_lang', value), locale);
    const job = planJob();
    await mockRehabApi(page, { job: { ...job, review: syntheticPlanReview(job.result) } });
    await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
    const workspace = page.locator('[data-plan-workstation]');
    await expect(workspace).toBeVisible();
    const safety = workspace.locator('[data-plan-safety-bar]');
    await expect(safety).toHaveCount(1);
    await expect(safety).not.toHaveAttribute('open', '');
    await safety.locator('[data-plan-safety-toggle]').click();
    await expect(safety).toHaveAttribute('open', '');
    await expect(safety.locator('[data-plan-safety-content]')).toBeVisible();
    await safety.locator('[data-plan-safety-toggle]').click();
    await expect(safety).not.toHaveAttribute('open', '');
    // The owner's reference (FINAL_v2) keeps "Patient preview" beside the decision: one entry, in the foot bar.
    await expect(workspace.locator('[data-plan-decision-bar] [data-patient-preview-open]')).toHaveCount(1);
    await expect(workspace.locator('[data-bar-action="approve"]')).toHaveCount(1);
    await expect(workspace.locator('[data-plan-tab-panel]')).toHaveCount(0);
    await expect(workspace.locator('[data-exercise-row]').first()).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    const geometry = await workspace.evaluate(root => ({
      width: root.clientWidth, scrollWidth: root.scrollWidth,
      header: root.querySelector('[data-plan-identity]')!.getBoundingClientRect().height,
      documentWidth: document.documentElement.scrollWidth,
      viewportWidth: document.documentElement.clientWidth,
    }));
    expect(geometry.scrollWidth).toBeLessThanOrEqual(geometry.width + 1);
    expect(geometry.documentWidth).toBeLessThanOrEqual(geometry.viewportWidth + 1);
    expect(geometry.header).toBeLessThanOrEqual(190);
    await testInfo.attach('geometry', { body: JSON.stringify(geometry), contentType: 'application/json' });
    await testInfo.attach('workstation', { body: await page.screenshot({ path: `D:/NewMyRehab/work/doctor-workstation-20261013/rendered-${locale}-${width}x${height}.png` }), contentType: 'image/png' });
  });
}

test('final approval submits once from the prescription without an optional-note detour', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  const job = planJob();
  const submitted: unknown[] = [];
  await mockRehabApi(page, { job: { ...job, review: syntheticPlanReview(job.result) }, onApprove: body => submitted.push(body) });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  const approve = page.locator('[data-bar-action="approve"]');
  await expect(approve).toBeEnabled();
  await page.locator('[data-plan-navigation] [data-plan-nav="phases"]').click();
  await approve.click();
  await page.locator('[data-dialog-confirm]').click();
  await expect.poll(() => submitted.length).toBe(1);
  expect(submitted[0]).toMatchObject({ expected_patient_id: 42, expected_edit_count: 0 });
});

test('expanded workstation meets automated WCAG 2.2 AA checks', async ({ page }, testInfo) => {
  const job = planJob();
  await mockRehabApi(page, { job: { ...job, review: syntheticPlanReview(job.result) } });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await page.locator('[data-plan-safety-toggle]').click();
  const audit = await new AxeBuilder({ page }).include('[data-plan-workstation]').withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa']).analyze();
  await testInfo.attach('axe', { body: JSON.stringify(audit), contentType: 'application/json' });
  expect(audit.violations).toEqual([]);
});

test('signed acute state stays visible collapsed when detailed concern wording is unavailable', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { job: { ...planJob(), result: acuteReview.result, review: acuteReview.review } });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  const safety = page.locator('[data-plan-safety-bar]');
  await expect(safety).not.toHaveAttribute('open', '');
  await expect(safety).toHaveAttribute('data-current-acute', 'true');
  await expect(safety.locator('[data-plan-current-acute]')).toBeVisible();
  await expect(page.locator('[data-bar-action="approve"]')).toBeDisabled();
});

test('Reject records the decision with its reason and never invokes delivery', async ({ page }) => {
  const job = planJob();
  const writes: { path: string; body: unknown }[] = [];
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { job: { ...job, review: syntheticPlanReview(job.result) } });
  await page.route('**/plans/jobs/*/reject', async route => {
    writes.push({ path: new URL(route.request().url()).pathname, body: route.request().postDataJSON() });
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
      job_id: PLAN_JOB, status: 'rejected', rejected_at: '2026-10-13T06:00:00Z', rejection_reason: 'Wrong patient history.',
    }) });
  });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await page.locator('#rejection-reason').fill('Wrong patient history.');
  await page.locator('[data-bar-action="reject"]').click();
  await page.locator('[data-dialog-confirm]').click();
  await expect.poll(() => writes.length, { timeout: 3000 }).toBe(1);
  expect(writes[0]).toEqual({ path: `/api/plans/jobs/${PLAN_JOB}/reject`, body: { reason: 'Wrong patient history.' } });
  await expect(page.locator('[data-testid="activation-receipt"]')).toHaveCount(0);
});

test('uncertainty deep link opens both disclosures and focuses its actual location', async ({ page }) => {
  const job = planJob({ result: { ...planJob().result, uncertainty: ['Synthetic uncertainty statement.'] } });
  await mockRehabApi(page, { job: { ...job, review: syntheticPlanReview(job.result) } });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}#plan-uncertainty`);
  await expect(page.locator('[data-plan-safety-bar]')).toHaveAttribute('open', '');
  await expect(page.locator('#plan-uncertainty')).toHaveAttribute('open', '');
  await expect(page.locator('#plan-uncertainty')).toContainText('Synthetic uncertainty statement.');
  await expect(page.locator('#plan-uncertainty')).toBeFocused();
});

test('authoritative acute review remains visible without a legacy detail record', async ({ page }) => {
  const result = structuredClone(acuteReview.result);
  delete (result.__meta.artifact as Record<string, unknown>).safety_review;
  await mockRehabApi(page, { job: { ...planJob(), result, review: acuteReview.review } });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  const safety = page.locator('[data-plan-safety-bar]');
  await expect(safety).not.toHaveAttribute('open', '');
  await expect(safety).toHaveAttribute('data-current-acute', 'true');
  await expect(safety.locator('[data-plan-current-acute]')).toBeVisible();
  await expect(page.locator('[data-bar-action="approve"]')).toBeDisabled();
});
