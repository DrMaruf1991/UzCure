import { expect, test } from '@playwright/test';
import { PLAN_JOB, SESSION, mockRehabApi, planJob } from './fixtures/rehab-generation';
import { syntheticPlanReview } from './fixtures/review-contract';
import decisionsOnly from '../contracts/plan-review/1.2.0/fixtures/jobs/decisions_only.json';
import type { PlanReview } from '../src/lib/plan-review-contract';

function criticalJob(revision: number, master: string, language = 'en') {
  const copied = structuredClone(planJob().result);
  const result = { ...copied, __meta: copied.__meta as Record<string, unknown> };
  result.__meta = { ...result.__meta, presentation: {
    contract_version: 'clinical_master/1', scope: 'plan_body', master_revision: master.repeat(64),
    presentation_revision: 'd'.repeat(64), requested_language: language, displayed_language: language,
    requested_state: 'READY', view_state: 'READY', authority: 'doctor_edit', editable: true,
    available_languages: ['en', 'ru'], refresh: { eligible: false, reason: 'PRESENTATIONS_CURRENT' },
  } };
  const review = syntheticPlanReview(result, { revision });
  review.readiness.blockers = [{ reason: 'CRITICAL_ACK_REQUIRED', details: {}, resolution: 'approval_request' }];
  review.readiness.approvable = false;
  review.readiness.ready_for_decision = true;
  return planJob({ result, review, edit_count: revision, output_language: language });
}

for (const staleReadRevision of [0, 1]) test(`an older presentation read at revision ${staleReadRevision} cannot replace a completed edit readback`, async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  let current = criticalJob(0, 'a');
  const old = criticalJob(staleReadRevision, 'a', 'ru');
  let release!: () => void;
  let delayed = false;
  let fulfilled = false;
  const hold = new Promise<void>(resolve => { release = resolve; });
  await mockRehabApi(page, { job: current });
  await page.route('**/plans/jobs/**', async route => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith(`/${PLAN_JOB}/edit`)) {
      current = criticalJob(1, 'b');
      current.result.plan_metadata.diagnosis_short = 'Synthetic edited diagnosis';
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ job_id: PLAN_JOB, edit_count: 1, status: 'succeeded' }) });
    }
    if (!url.pathname.endsWith(`/${PLAN_JOB}`)) return route.fallback();
    if (url.searchParams.get('presentation_language') === 'ru') {
      delayed = true;
      await hold;
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(old) });
      fulfilled = true;
      return;
    }
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(current) });
  });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await page.locator('[data-presentation-language="ru"]').click();
  await expect.poll(() => delayed).toBe(true);
  // A newly selected language must withhold the previous body's editors.
  // Return to its explicit language while the older RU response remains held;
  // that old response must still never overwrite the later accepted edit.
  await expect(page.locator('[data-plan-edit-diagnosis]')).toHaveCount(0);
  await page.locator('[data-presentation-language="en"]').click();
  await page.locator('[data-plan-edit-diagnosis]').click();
  const form = page.locator('[data-section-form="diagnosis"]');
  await form.getByRole('textbox', { name: 'Diagnosis', exact: true }).fill('Synthetic edited diagnosis');
  await form.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.locator('[data-plan-master-revision]')).toHaveAttribute('data-plan-master-revision', 'b'.repeat(64));
  release();
  // Navigation cancels the old fetch, so Chrome need not emit a response event.
  // Complete the held fixture and prove the later authoritative edit survives.
  await expect.poll(() => fulfilled).toBe(true);
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  await expect(page.locator('[data-plan-master-revision]')).toHaveAttribute('data-plan-master-revision', 'b'.repeat(64));
});

for (const changed of ['edit', 'master', 'unchanged'] as const) {
  test(`critical acknowledgment is ${changed === 'unchanged' ? 'retained for unchanged authority' : `cleared for changed ${changed}`} on presentation read`, async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
    const first = criticalJob(0, 'a');
    const expectedMaster = changed === 'unchanged' ? 'a' : 'b';
    const next = criticalJob(changed === 'edit' ? 1 : 0, expectedMaster, 'ru');
    await mockRehabApi(page, { job: first });
    await page.route(`**/plans/jobs/${PLAN_JOB}?presentation_language=ru`, route => route.fulfill({
      status: 200, contentType: 'application/json', body: JSON.stringify(next),
    }));
    await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
    const ack = page.locator('#critical-safety-acknowledgement');
    await ack.check();
    await expect(ack).toBeChecked();
    await page.locator('[data-presentation-language="ru"]').click();
    await expect(page.locator('[data-plan-master-revision]')).toHaveAttribute('data-plan-master-revision', expectedMaster.repeat(64));
    if (changed === 'unchanged') await expect(ack).toBeChecked();
    else await expect(ack).not.toBeChecked();
  });
}

test('presentation switching is withheld during accepted edit readback', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  let edited = false;
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  const next = criticalJob(1, 'b');
  await mockRehabApi(page, { job: criticalJob(0, 'a') });
  await page.route('**/plans/jobs/**', async route => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith(`/${PLAN_JOB}/edit`)) {
      edited = true;
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ job_id: PLAN_JOB, edit_count: 1, status: 'succeeded' }) });
    }
    if (!url.pathname.endsWith(`/${PLAN_JOB}`)) return route.fallback();
    if (url.searchParams.has('presentation_language')) return route.fulfill({ status: 503 });
    if (edited) await held;
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(edited ? next : criticalJob(0, 'a')) });
  });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await page.locator('[data-plan-edit-diagnosis]').click();
  const form = page.locator('[data-section-form="diagnosis"]');
  await form.getByRole('textbox', { name: 'Diagnosis', exact: true }).fill('Synthetic edited diagnosis');
  await form.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.locator('[data-revision-readback="reading"]')).toBeVisible();
  await expect(page.locator('[data-presentation-language="ru"]')).toBeDisabled();
  release();
  await expect(page.locator('[data-plan-master-revision]')).toHaveAttribute('data-plan-master-revision', 'b'.repeat(64));
});

test('a refused edit retains the saved review and keeps approval blocked by its open editor', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { job: criticalJob(0, 'a') });
  let saves = 0;
  await page.route(`**/plans/jobs/${PLAN_JOB}/edit`, route => {
    saves++;
    return route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ detail: 'Synthetic concurrent revision conflict' }) });
  });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  const ack = page.locator('#critical-safety-acknowledgement');
  await ack.check();
  await page.locator('[data-plan-edit-diagnosis]').click();
  const form = page.locator('[data-section-form="diagnosis"]');
  await form.getByRole('textbox', { name: 'Diagnosis', exact: true }).fill('Synthetic rejected diagnosis');
  await form.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(form.locator('[data-section-form-error]')).toBeVisible();
  expect(saves).toBe(1);
  await expect(ack).toBeChecked();
  await expect(page.locator('[data-plan-master-revision]')).toHaveAttribute('data-plan-master-revision', 'a'.repeat(64));
  await expect(page.locator('[data-revision-readback]')).toHaveCount(0);
  await expect(page.locator('button[form="plan-approve-form"]')).toBeDisabled();
});

test('new same-route job intent retires prior patient review and accepts the requested job', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { job: criticalJob(0, 'a') });
  const second = { ...criticalJob(0, 'b'), job_id: 'astra-synthetic-job-two', patient_id: 43 };
  await page.route('**/plans/jobs/astra-synthetic-job-two', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(second) }));
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await page.locator('#critical-safety-acknowledgement').check();
  await page.evaluate(() => window.history.pushState(null, '', '/dashboard/composer?job_id=astra-synthetic-job-two'));
  await expect(page.locator('[data-plan-master-revision]')).toHaveAttribute('data-plan-master-revision', 'b'.repeat(64));
  await expect(page.locator('#critical-safety-acknowledgement')).not.toBeChecked();
});

test('a pending language read withholds edits and decisions, then restores the unsaved finding answer', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  const make = (language: string) => {
    const job = criticalJob(0, 'a', language);
    const presentation = (job.result.__meta as Record<string, unknown>).presentation as Record<string, unknown>;
    presentation.requested_language = 'en';
    presentation.requested_view_language = language;
    return { ...job, review: structuredClone(decisionsOnly.review) as PlanReview,
      result: { ...job.result, findings: structuredClone(decisionsOnly.result.findings) } };
  };
  await mockRehabApi(page, { job: make('en') });
  let release!: () => void;
  let pending = false;
  const held = new Promise<void>(resolve => { release = resolve; });
  const writes: string[] = [];
  page.on('request', request => {
    if (request.url().includes('/plans/') && request.method() !== 'GET') writes.push(request.url());
  });
  await page.route(`**/plans/jobs/${PLAN_JOB}?presentation_language=ru`, async route => {
    pending = true;
    await held;
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(make('ru')) });
  });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  const safety = page.locator('[data-plan-safety-bar]');
  if (await safety.getAttribute('open') === null) await safety.locator('[data-plan-safety-toggle]').click();
  const decision = page.locator('[data-decision-for="f-decide-1"]');
  await decision.getByRole('radio', { name: 'Acknowledge', exact: true }).check();
  await decision.getByRole('textbox', { name: 'Note (optional)', exact: true }).fill('Unsaved patient-specific review');
  await page.locator('[data-presentation-language="ru"]').click();
  await expect.poll(() => pending).toBe(true);
  await expect(page.locator('[data-plan-edit-diagnosis]')).toHaveCount(0);
  await expect(page.locator('[data-decision-for="f-decide-1"]')).toHaveCount(0);
  await expect(page.locator('[data-plan-not-ready]')).toHaveCount(0);
  await expect(page.locator('[data-bar-action="approve"]')).toBeDisabled();
  await expect(page.locator('[data-bar-action="reject"]')).toBeDisabled();
  await page.locator('#plan-approve-form').evaluate(form => (form as HTMLFormElement).requestSubmit());
  expect(writes).toEqual([]);
  release();
  await expect(page.locator('[data-plan-displayed-language]')).toHaveAttribute('data-plan-displayed-language', 'ru');
  await expect(page.locator('[data-plan-edit-diagnosis]')).toBeVisible();
  await expect(decision.getByRole('radio', { name: 'Acknowledge', exact: true })).toBeChecked();
  await expect(decision.getByRole('textbox', { name: 'Note (optional)', exact: true })).toHaveValue('Unsaved patient-specific review');
  await expect(page.locator('[data-bar-action="approve"]')).toBeEnabled();
  expect(writes).toEqual([]);
});

test('ordinary read-only access can still choose a plan language', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { job: criticalJob(0, 'a') });
  await page.route('**/auth/session-context', route => route.fulfill({ status: 200, contentType: 'application/json',
    body: JSON.stringify({ ...SESSION, workspace_read_only: true }) }));
  await page.route(`**/plans/jobs/${PLAN_JOB}?presentation_language=ru`, route => route.fulfill({ status: 200,
    contentType: 'application/json', body: JSON.stringify(criticalJob(0, 'a', 'ru')) }));
  const writes: string[] = [];
  page.on('request', request => {
    if (request.url().includes('/plans/') && request.method() !== 'GET') writes.push(request.url());
  });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await expect(page.locator('[data-plan-edit-diagnosis]')).toHaveCount(0);
  await expect(page.locator('[data-bar-action="approve"]')).toBeDisabled();
  const language = page.locator('[data-presentation-language="ru"]');
  await expect(language).toBeEnabled();
  await language.click();
  await expect(page.locator('[data-plan-displayed-language]')).toHaveAttribute('data-plan-displayed-language', 'ru');
  await expect(page.locator('[data-plan-edit-diagnosis]')).toHaveCount(0);
  await expect(page.locator('[data-bar-action="approve"]')).toBeDisabled();
  expect(writes).toEqual([]);
});
