/* Input → Progression → Plan without a jump (A-FE-2: CLS < 0.02), and the
 * decision one click away on the long plan. Layout shifts are summed by a
 * PerformanceObserver installed before the first paint; shifts within 500 ms
 * of the doctor's own input (hadRecentInput) are excluded, exactly as CLS
 * excludes them. */
import { expect, test } from '@playwright/test';

import { PATIENT_ID, jobRecord, serveJobRecord } from './fixtures/job-records';
import { longRejectionExchange } from './fixtures/workspace-variants/long-rejection';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
/* At least 20 words: the case history is 20 to 900 words (owner, 2026-09-29;
   a2d0b065), and Generate stays disabled under it. */
const CASE = 'Synthetic case: 64-year-old man, subacute ischaemic stroke, walks 20 m with a frame and standby assistance, no falls, goal: climb the stairs at home within eight weeks.';

for (const [w, h] of [[1366, 768], [1920, 1080], [1093, 614]] as const) {
  test(`the handover from input to plan shifts less than 0.02 at ${w}x${h}`, async ({ page }) => {
    await page.setViewportSize({ width: w, height: h });
    await page.addInitScript(() => {
      const store = window as unknown as { __cls: number; __shifts: string[] };
      store.__cls = 0;
      store.__shifts = [];
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries() as Array<PerformanceEntry & { value: number; hadRecentInput: boolean; sources?: Array<{ node?: Node | null }> }>) {
          if (entry.hadRecentInput) continue;
          store.__cls += entry.value;
          store.__shifts.push(`${entry.value.toFixed(4)} ${(entry.sources ?? []).map((s) => (s.node as Element | null)?.getAttribute?.('class') ?? '?').join(' | ')}`);
        }
      }).observe({ type: 'layout-shift', buffered: true });
    });
    const job = jobRecord('assess-running', { poll_after_ms: 400 });
    await serveJobRecord(page, job, async (route, path, method) => {
      if (path !== '/plans/jobs' || method !== 'POST') return false;
      await route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ job_id: job.job_id, status: 'queued' }) });
      return true;
    });
    await page.goto(`${basePath}/dashboard/composer?patient_id=${PATIENT_ID}`);
    await page.locator('#composer-history').fill(CASE);
    await page.locator('button[type=submit][form="composer-form"]').click();
    await page.locator('[data-screen="progress"]').waitFor({ state: 'visible', timeout: 60_000 });
    for (const name of ['author-running', 'verify-running'] as const) {
      Object.assign(job, jobRecord(name, { job_id: job.job_id, poll_after_ms: 400 }));
      await page.waitForTimeout(1200);
    }
    Object.assign(job, jobRecord('succeeded', { job_id: job.job_id }));
    await page.locator('[data-screen="plan"]').waitFor({ state: 'visible', timeout: 30_000 });
    await page.waitForTimeout(1500);
    const { cls, shifts } = await page.evaluate(() => {
      const store = window as unknown as { __cls: number; __shifts: string[] };
      return { cls: store.__cls, shifts: store.__shifts };
    });
    console.log(`CLS ${w}x${h}: ${cls.toFixed(4)}`);
    expect(cls, shifts.join('\n')).toBeLessThan(0.02);
  });
}

for (const [w, h] of [[1920, 1080], [1440, 900], [1280, 720]] as const) {
  test(`the decision is one click away on the long plan at ${w}x${h}`, async ({ page }) => {
    await page.setViewportSize({ width: w, height: h });
    const captured = longRejectionExchange();
    const job = captured.job;
    const sent: unknown[] = [];
    await serveJobRecord(page, job, async (route, path, method) => {
      if (method !== 'POST' || path !== `/plans/jobs/${job.job_id}/reject`) return false;
      sent.push(route.request().postDataJSON());
      Object.assign(job, captured.rejectedJob);
      await route.fulfill({ status: captured.response.status, contentType: 'application/json', body: JSON.stringify(captured.response.body) });
      return true;
    });
    await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`);
    await page.locator('[data-screen="plan"]').waitFor({ state: 'visible', timeout: 90_000 });
    /* The bar submits the real decision from where the doctor is reading: a
       stated reason, the bar's reject, and the dialog's confirm. */
    await expect(page.locator('[data-uz-loader]')).toHaveCount(0);
    await expect(page.locator('[data-plan-main] #plan-decision')).toHaveCount(1);
    await page.locator('#phases').scrollIntoViewIfNeeded();
    const go = page.locator('[data-plan-decision-bar] [data-bar-action="reject"]');
    await expect(go).toBeVisible();
    await expect(go).toBeEnabled();
    await page.locator('#rejection-reason').fill('Synthetic rejection reason.');
    await go.click();
    await page.locator('[data-dialog-confirm]').click();
    await expect.poll(() => sent).toEqual([{ ...captured.request, reason: 'Synthetic rejection reason.' }]);
    await expect(page.locator('[data-bar-action="reject"]')).toHaveCount(0);
    await expect(page.locator('[data-bar-action="approve"]')).toHaveCount(0);
    await expect(page.locator('#plan-review-message')).toContainText('Plan rejected');
    /* Standing surfaces, counted as surfaces: the chapter strip, the review
       column, and at most one prescription header row in view. */
    const standing = await page.evaluate(() => {
      const positioned = [...document.querySelectorAll<HTMLElement>('main *')]
        .filter((el) => ['sticky', 'fixed'].includes(getComputedStyle(el).position) && el.getBoundingClientRect().height > 0)
        // The doctor review panel (owner directive 2026-10-17) stands BESIDE the plan in its own
        // column, never between the doctor and the decision; it is not a covering surface.
        .filter((el) => !el.closest('[data-plan-review-panel]'))
        // BaseUI's clipped hidden input ends at x=0. A vertical-only test
        // counted it as a standing surface although none is on screen.
        .filter((el) => { const b = el.getBoundingClientRect(); return b.width > 0 && b.right > 0 && b.left < innerWidth && b.bottom > 0 && b.top < innerHeight; });
      // The sticky cells of one prescription header are one actual surface.
      // Distinct unknown positioned nodes remain distinct, even with one class.
      const owners = [...new Set(positioned.map(el => el.closest('[data-exercise-head]') ?? el))];
      return owners.map((el) => `${el.tagName} ${[...el.attributes].filter(a => a.name.startsWith('data-')).map(a => `${a.name}=${a.value}`).join(' ')} ${el.getAttribute('class') ?? ''}`);
    });
    expect(standing.length, standing.join(', ')).toBeLessThanOrEqual(3);
  });
}

/* ---- The progression moves nothing that the doctor is reading (2026-09-25) ----
 * Three roots, each reproduced before it was fixed:
 *  - a status notice (unavailable, stalled, cancelling) arrived in a zero-height
 *    slot and moved the centred instrument;
 *  - when a run stopped, "Run in background" and "Cancel" were removed, the
 *    patient line unwrapped (44 -> 22 px) and everything under it moved;
 *  - the hand-over to a produced plan ran after paint, so a one-frame "plan
 *    ready" screen could be painted and replaced: CLS 0.0365, 1 in 8 runs on a
 *    slowed browser. */
function observeShifts() {
  const s = window as unknown as { __cls: number; __s: string[] };
  s.__cls = 0;
  s.__s = [];
  /* A shifted node is named by the progression hook it stands in (the patient
     line, the instrument, the substate slot, the outcome), else by its class. */
  const nameOf = (node: Node | null | undefined): string => {
    const el = node instanceof Element ? node : null;
    if (!el) return '?';
    const hook = el.closest('[data-progression-patient], [data-progression-instrument], [data-progression-substate], [data-progression-outcome]');
    if (hook) return [...hook.attributes].map((a) => a.name).find((n) => n.startsWith('data-progression-')) ?? '?';
    return el.getAttribute('class')?.split(' ')[0] ?? '?';
  };
  new PerformanceObserver((list) => {
    for (const e of list.getEntries() as Array<PerformanceEntry & { value: number; hadRecentInput: boolean; sources?: Array<{ node?: Node | null }> }>) {
      if (e.hadRecentInput) continue;
      s.__cls += e.value;
      s.__s.push(`${e.value.toFixed(4)} ${(e.sources ?? []).map((x) => nameOf(x.node)).join(' | ')}`);
    }
  }).observe({ type: 'layout-shift', buffered: true });
}
const shifts = (page: import('@playwright/test').Page) => page.evaluate(() => { const x = window as unknown as { __cls: number; __s: string[] }; return { cls: x.__cls, s: x.__s }; });

for (const [w, h] of [[1920, 1080], [1366, 768], [1093, 614]] as const) {
  test(`a status notice appearing and leaving mid-run moves nothing at ${w}x${h}`, async ({ page }) => {
    await page.setViewportSize({ width: w, height: h });
    await page.addInitScript(observeShifts);
    const job = jobRecord('author-running', { poll_after_ms: 400 });
    let failPolls = false;
    await serveJobRecord(page, job, async (route, path, method) => {
      if (failPolls && method === 'GET' && path === `/plans/jobs/${job.job_id}`) { await route.fulfill({ status: 503, body: '' }); return true; }
      return false;
    });
    await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`);
    await page.locator('[data-screen="progress"]').waitFor({ state: 'visible', timeout: 60_000 });
    await page.waitForTimeout(1500);
    const before = (await shifts(page)).cls;
    failPolls = true;
    await expect(page.locator('[data-progression-unread="true"]')).toBeVisible({ timeout: 30_000 });
    failPolls = false;
    await expect(page.locator('[data-progression-unread="true"]')).toHaveCount(0, { timeout: 30_000 });
    await page.waitForTimeout(800);
    const after = await shifts(page);
    expect(after.cls - before, after.s.join('\n')).toBeLessThan(0.0001);
  });
}

test('a run that stops stays where it was: the patient line and the panel head do not move', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await page.addInitScript(observeShifts);
  const job = jobRecord('verify-running', { poll_after_ms: 400 });
  await serveJobRecord(page, job);
  await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`);
  await page.locator('[data-screen="progress"]').waitFor({ state: 'visible', timeout: 60_000 });
  await page.waitForTimeout(1200);
  /* The patient line in the panel's head (the rebuilt progression, 8c863cd1:
     `data-progression-patient`); the controls beside it keep their place once
     the run stops, so nothing in the head moves. */
  const patient = await page.locator('[data-progression-patient]').boundingBox();
  const seen = (await shifts(page)).s.length;
  Object.assign(job, jobRecord('needs-clinician-input', { job_id: job.job_id }));
  await expect(page.locator('[data-screen="progress"]')).toHaveAttribute('data-progression-state', 'clinical_review_required', { timeout: 30_000 });
  await page.waitForTimeout(800);
  expect(await page.locator('[data-progression-patient]').boundingBox(), 'the patient line keeps its box').toEqual(patient);
  const after = await shifts(page);
  const moved = after.s.slice(seen).filter((line) => /data-progression-patient/.test(line));
  expect(moved, after.s.join('\n')).toEqual([]);
  /* Once settled the outcome leads the panel, above the instrument (8c863cd1:
     "the outcome leading the panel once the run settles"), so the instrument's
     move is the design; the outcome itself is what the doctor reads next. */
  await expect(page.locator('[data-progression-outcome]')).toBeVisible();
  // "Run in background" and "Cancel" no longer apply: out of sight, out of reach.
  await expect(page.getByRole('button', { name: 'Cancel' })).toHaveCount(0);
});

for (let run = 0; run < 4; run++) {
  test(`the hand-over stays under 0.02 on a slowed browser with slow answers (run ${run + 1})`, async ({ page }) => {
    await page.setViewportSize({ width: 1920, height: 1080 });
    const cdp = await page.context().newCDPSession(page);
    await cdp.send('Emulation.setCPUThrottlingRate', { rate: 6 });
    await page.addInitScript(observeShifts);
    await page.route('**/api/**', async (route) => { await new Promise((r) => setTimeout(r, 300 + ((run * 337) % 900))); await route.fallback(); });
    const job = jobRecord('assess-running', { poll_after_ms: 400 });
    await serveJobRecord(page, job, async (route, path, method) => {
      if (path !== '/plans/jobs' || method !== 'POST') return false;
      await route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ job_id: job.job_id, status: 'queued' }) });
      return true;
    });
    await page.goto(`${basePath}/dashboard/composer?patient_id=${PATIENT_ID}`);
    await page.locator('#composer-history').fill(CASE);
    await page.locator('button[type=submit][form="composer-form"]').click();
    await page.locator('[data-screen="progress"]').waitFor({ state: 'visible', timeout: 60_000 });
    for (const name of ['author-running', 'verify-running'] as const) {
      Object.assign(job, jobRecord(name, { job_id: job.job_id, poll_after_ms: 400 }));
      await page.waitForTimeout(2500);
    }
    Object.assign(job, jobRecord('succeeded', { job_id: job.job_id }));
    await page.locator('[data-screen="plan"]').waitFor({ state: 'visible', timeout: 90_000 });
    await page.waitForTimeout(2500);
    const { cls, s } = await shifts(page);
    expect(cls, s.join('\n')).toBeLessThan(0.02);
  });
}
