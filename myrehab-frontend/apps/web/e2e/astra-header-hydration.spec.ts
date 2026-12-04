import { expect, test } from '@playwright/test';
import { PLAN_JOB, mockRehabApi, planJob } from './fixtures/rehab-generation';
import { syntheticPlanReview } from './fixtures/review-contract';
import { PLAN_WORKSTATION_COPY } from '../src/lib/plan-workstation-copy';

const cases = [...(['en', 'ru', 'uz', 'uz-Cyrl'] as const).map(locale => ({ locale, movedFocus: false })), { locale: 'en' as const, movedFocus: true }];
for (const { locale, movedFocus } of cases) test(`${locale}/${movedFocus ? 'moved focus' : 'lost focus'}: refused diagnosis edit has valid HTML and retains accessible error and draft`, async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.addInitScript(language => localStorage.setItem('myrehab_lang', language), locale);
  const errors: string[] = [];
  page.on('console', message => { if (message.type() === 'error' && /hydration|cannot be a descendant|cannot contain a nested/i.test(message.text())) errors.push(message.text()); });
  page.on('pageerror', error => errors.push(error.message));
  const copied = structuredClone(planJob().result);
  const result = { ...copied, __meta: { ...copied.__meta, presentation: {
    contract_version: 'clinical_master/1', scope: 'plan_body', master_revision: 'a'.repeat(64), presentation_revision: 'b'.repeat(64),
    requested_language: 'en', displayed_language: 'en', requested_state: 'READY', view_state: 'READY', authority: 'doctor_edit', editable: true,
    available_languages: ['en', 'ru', 'uz', 'uz-cyrl'], refresh: { eligible: false, reason: 'PRESENTATIONS_CURRENT' },
  } } };
  await mockRehabApi(page, { job: planJob({ result, review: syntheticPlanReview(result, { revision: 0 }) }) });
  let release!: () => void;
  let writes = 0;
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route(`**/plans/jobs/${PLAN_JOB}/edit`, async route => {
    writes++;
    if (movedFocus) await held;
    return route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ detail: 'Synthetic concurrent revision conflict' }) });
  });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await page.locator('[data-plan-edit-diagnosis]').click();
  const form = page.locator('[data-section-form="diagnosis"]');
  const draft = 'Synthetic retained diagnosis';
  const textbox = form.getByRole('textbox', { name: PLAN_WORKSTATION_COPY[locale].diagnosis, exact: true });
  await textbox.fill(draft);
  await form.locator('button[type="submit"]').click();
  const outside = page.locator('a[href="/dashboard/settings"]').first();
  if (movedFocus) { await outside.focus(); release(); }
  const alert = form.locator('[data-section-form-error]');
  await expect(alert).toBeVisible();
  await expect(alert).toHaveAttribute('role', 'alert');
  const message = await alert.innerText();
  expect(message.trim().length).toBeGreaterThan(10);
  await expect(textbox).toHaveValue(draft);
  if (movedFocus) await expect(outside).toBeFocused();
  else await expect(alert).toBeFocused();
  await expect(page.locator('[data-bar-action="approve"]')).toBeDisabled();
  await expect(page.locator('[data-plan-master-revision]')).toHaveAttribute('data-plan-master-revision', 'a'.repeat(64));
  expect(writes).toBe(1);
  expect(errors).toEqual([]);
  for (const width of [1280, 2560]) {
    await page.setViewportSize({ width, height: width === 1280 ? 720 : 1440 });
    await expect(alert).toBeVisible();
    await expect(alert).toHaveText(message, { useInnerText: true });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
  }
  await textbox.press('Escape');
  await expect(form).toHaveCount(0);
  await expect(page.locator('[data-plan-edit-diagnosis]')).toBeFocused();
});

test('a refused save from a retired job cannot focus the new job workspace', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  const base = planJob();
  (base.result.__meta as Record<string, unknown>).presentation = {
    contract_version: 'clinical_master/1', scope: 'plan_body', master_revision: 'a'.repeat(64), presentation_revision: 'b'.repeat(64),
    requested_language: 'en', displayed_language: 'en', requested_state: 'READY', view_state: 'READY', authority: 'doctor_edit', editable: true,
    available_languages: ['en'], refresh: { eligible: false, reason: 'PRESENTATIONS_CURRENT' },
  };
  const first = { ...base, review: syntheticPlanReview(base.result, { revision: 0 }) };
  await mockRehabApi(page, { job: first });
  let release!: () => void;
  let fulfilled = false;
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route(`**/plans/jobs/${PLAN_JOB}/edit`, async route => {
    await held;
    await route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ detail: 'Synthetic retired conflict' }) });
    fulfilled = true;
  });
  const nextId = 'astra-hydration-new-job';
  const result = structuredClone(first.result);
  result.plan_metadata.diagnosis_short = 'Synthetic new job diagnosis';
  const next = planJob({ job_id: nextId, result, review: syntheticPlanReview(result, { revision: 0 }) });
  await page.route(`**/plans/jobs/${nextId}`, route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(next) }));
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await page.locator('[data-plan-edit-diagnosis]').click();
  const form = page.locator('[data-section-form="diagnosis"]');
  await form.getByRole('textbox', { name: 'Diagnosis', exact: true }).fill('Synthetic old job edit');
  await form.locator('button[type="submit"]').click();
  await page.evaluate(job => history.pushState(null, '', `?job_id=${job}`), nextId);
  await expect(page.getByRole('heading', { name: 'Synthetic new job diagnosis', exact: true })).toBeVisible();
  const outside = page.locator('a[href="/dashboard/settings"]').first();
  await outside.focus();
  release();
  await expect.poll(() => fulfilled).toBe(true);
  await expect(outside).toBeFocused();
  await expect(page.locator('[data-section-form-error]')).toHaveCount(0);
});
