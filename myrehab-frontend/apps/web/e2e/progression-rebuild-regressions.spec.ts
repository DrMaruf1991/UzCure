/* WHAT THE ALIGN REBUILD OF THE PROGRESS SCREEN (8c863cd1) STOPPED TELLING
 * THE DOCTOR, read off the painted screen alone.
 *
 * Each test is one defect the rebuild introduced and this branch fixed. They
 * assert only visible DOM and the locale files, not the screen's condition
 * statement, so the same file runs against the rebuild as it shipped and
 * fails there on the defect itself.
 */
import { expect, test, type Page } from '@playwright/test';

import { API_GLOB, PATIENT_ID, RUN_JOB, SESSION, ROSTER, apiPath, mockRehabApi, planJob, runningJob } from './fixtures/rehab-generation';
import cancelled from './fixtures/recorded-progress-cancelled.json';
import { asServed } from './support/server-phases';
import en from '../src/locales/en.json';

/** A job endpoint whose answer the test changes between polls. */
async function serveBox(page: Page, first: Record<string, unknown>) {
  const box = { payload: first, refuse: null as number | null, reads: 0 };
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await page.route(API_GLOB, async (route) => {
    const path = apiPath(route.request().url());
    const json = (body: unknown, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/auth/session-context') return json(SESSION);
    if (path === '/doctor-patient/my') return json(ROSTER);
    if (path === '/plans/jobs') return json({ items: [] });
    if (path === `/plans/jobs/${RUN_JOB}`) {
      box.reads += 1;
      if (box.refuse !== null) return json({ detail: 'refused' }, box.refuse);
      return json(asServed(box.payload));
    }
    return route.fulfill({ status: 404, body: '{}' });
  });
  return box;
}

test('a stopped stage states how long it ran, up to the accepted cancellation', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { job: { ...cancelled, job_id: RUN_JOB, patient_id: PATIENT_ID } });
  await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
  // 12:54:17.717 (stage start) to 12:54:18.815 (cancellation accepted).
  await expect(page.locator('[data-clinical-stage="assess_patient_context"] [data-phase-time]')).toHaveText('0:01');
});

test('a phase whose duration the record cannot establish says so, never blank', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { job: runningJob('repair_rejected_artifact_paths', {
    stage_timeline: [{ stage: 'assess_patient_context', state: 'complete', started_at: '2026-09-09T15:12:24Z', ended_at: '2026-09-09T15:13:28Z', seconds: 63.77, calls: 1 }],
  }) });
  await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
  const times = page.locator('[data-progression-phases] [data-phase-time]');
  await expect(times).toHaveText([en['prog.times.unrecorded'], en['prog.times.unrecorded'], en['prog.times.unrecorded']]);
});

test('the nonvisual count is the count the dial prints', async ({ page }) => {
  const stage = (id: string, state: string, at: number | null) => ({
    id, state,
    started_at: at === null ? null : `2026-09-21T12:00:${String(at).padStart(2, '0')}Z`,
    completed_at: at === null || state !== 'done' ? null : `2026-09-21T12:00:${String(at + 1).padStart(2, '0')}Z`,
  });
  const ids = ['prepare_case', 'assess_patient_context', 'check_readiness', 'retrieve_evidence', 'match_exercises', 'author_grounded_rehabilitation_plan', 'validate_prescriptions', 'verify_complete_artifact', 'repair_rejected_artifact_paths', 'recheck_repaired_artifact_paths', 'bind_demonstrations', 'prepare_review'];
  // Two stages done, the third running, the conditional repair pair not run.
  const clinical_stages = ids.map((id, i) => (i < 2 ? stage(id, 'done', i * 2) : i === 2 ? stage(id, 'active', 4) : stage(id, 'pending', null)));
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { job: runningJob('check_readiness', { clinical_stages }) });
  await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
  const dial = page.locator('[data-generation-dial]');
  await expect(dial).toHaveAttribute('aria-valuetext', '2/10');
  await expect(page.locator('[data-dial-count]')).toHaveText('2/10');
});

test('a refused read is not stated as a live run on the screen root', async ({ page }) => {
  const box = await serveBox(page, runningJob('author_grounded_rehabilitation_plan'));
  await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
  const screen = page.locator('[data-screen="progress"][data-progression-state]');
  await expect(screen).toHaveAttribute('data-progression-state', 'live');
  box.refuse = 404;
  await expect(screen.locator('[data-progression-refused]')).toBeVisible({ timeout: 20_000 });
  await expect(screen).toHaveAttribute('data-progression-state', 'refused');
});

test('the untranslated patient strip carries identity only, not the chart diagnosis', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { job: runningJob('author_grounded_rehabilitation_plan') });
  await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
  const strip = page.locator('[data-progression-patient]');
  await expect(strip).toContainText('Dilshod Karimov');
  await expect(strip).not.toContainText('Post-stroke gait rehabilitation');
});

for (const [width, height] of [[1280, 617], [1920, 1080]]) {
  test(`the ring and its clock are on the first screen under the heading at ${width}x${height}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
    await mockRehabApi(page, { job: runningJob('author_grounded_rehabilitation_plan') });
    await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
    await expect(page.locator('[data-generation-dial]')).toBeInViewport({ ratio: 1 });
    await expect(page.locator('[data-rg-clock]')).toBeInViewport({ ratio: 1 });
    const gap = await page.evaluate(() =>
      document.querySelector('[data-generation-dial]')!.getBoundingClientRect().top - document.querySelector('[data-progression-patient]')!.getBoundingClientRect().bottom);
    expect(gap, 'blank between the patient line and the ring').toBeLessThanOrEqual(48);
  });
}

test('a delivered plan opens with time frozen: no presentation timer between run and plan', async ({ page }) => {
  const box = await serveBox(page, runningJob('author_grounded_rehabilitation_plan'));
  await page.clock.install();
  await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
  await expect(page.locator('[data-screen="progress"][data-progression-state]')).toBeVisible({ timeout: 20_000 });
  // Let the run's own work (the page's chunks) settle before freezing time.
  await page.waitForLoadState('networkidle');
  await page.clock.pauseAt(await page.evaluate(() => Date.now()) + 1000);
  const reads = box.reads;
  box.payload = { ...planJob(), job_id: RUN_JOB };
  for (let i = 0; i < 60 && box.reads === reads; i += 1) await page.clock.runFor(100);
  expect(box.reads).toBeGreaterThan(reads);
  await expect(page.getByTestId('plan-workspace')).toBeVisible();
});
