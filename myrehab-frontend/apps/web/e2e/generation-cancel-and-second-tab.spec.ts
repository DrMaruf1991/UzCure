import { expect, test, type Page } from '@playwright/test';

import { API_GLOB, apiPath, mockRehabApi, PATIENT_ID, RUN_JOB, runningJob } from './fixtures/rehab-generation';
import { progression } from './support/progression';
import { serverPhases } from './support/server-phases';

/**
 * FE-5 / OM-95 / OM-100 / OM-106(e2e) / F-G15: paths the live test of record
 * never drives, pinned against the deployed screen's own code with the API
 * shapes the server returns.
 *
 *   1. Cancel. No spec clicked it. One click must not stop a generation; the
 *      confirmation sends exactly one DELETE; the server's cancelled record is
 *      then what the screen states.
 *   2. Two tabs, one patient (C6: one active generation per patient). The
 *      second tab's Generate is answered 200 `joined` with the first tab's job;
 *      it must name that job and not start or claim a second one.
 */

async function cancelState(page: Page) {
  let record: Record<string, unknown> = runningJob('author_grounded_rehabilitation_plan');
  const deletes: string[] = [];
  await mockRehabApi(page, { job: record });
  await page.route(API_GLOB, async (route) => {
    const path = apiPath(route.request().url());
    const method = route.request().method();
    if (path === `/plans/jobs/${RUN_JOB}` && method === 'DELETE') {
      deletes.push(path);
      record = { ...record, status: 'cancelled', progress_step: 'cancelled', liveness: 'terminal', phases: serverPhases('cancelled', 'cancelled'), completed_at: '2026-09-05T09:02:00Z' };
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ job_id: RUN_JOB, status: 'cancelled' }) });
    }
    if (path === `/plans/jobs/${RUN_JOB}` && method === 'GET') {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(record) });
    }
    return route.fallback();
  });
  return { deletes };
}

test('Cancel asks first; Go back sends nothing; the confirmation sends one DELETE and the cancelled record is stated', async ({ page }) => {
  const state = await cancelState(page);
  await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
  const screen = page.locator('[data-screen="progress"]');
  await expect(screen).toBeVisible({ timeout: 20_000 });
  const cancel = page.locator('[data-cancel-generation]');
  await expect(cancel).toBeEnabled();

  await cancel.click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible();
  await dialog.getByRole('button', { name: 'Go back' }).click();
  await expect(dialog).toHaveCount(0);
  expect(state.deletes, 'one click and Go back must not stop the run').toEqual([]);

  await cancel.click();
  await page.locator('[data-dialog-confirm]').click();
  await expect.poll(() => state.deletes.length).toBe(1);
  // The server's cancelled record is what the screen now states: settled, no Cancel.
  await expect.poll(async () => (await progression(page)).state, { timeout: 15_000 }).toBe('settled');
  expect((await progression(page)).outcome?.cancelled).toBe(true);
  await expect(page.locator('[data-cancel-generation]')).toBeDisabled();
  expect(state.deletes).toHaveLength(1);
});

test('an identical case answered by its earlier plan (200 reused) is said so, and Regenerate runs a new generation (C-C4)', async ({ page }) => {
  /* v2 routes.py enqueue_plan_job answers an identical request whose plan
     succeeded with 200 {reused: true, joined: false}. readEnqueued refused any
     200 that was not `joined`, so the receipt was treated as unconfirmed, and
     the doctor was never told no new generation ran. */
  const REUSED_JOB = 'reusedplanjob0001';
  const posts: Array<{ key: string; body: Record<string, unknown> }> = [];
  const receiptReads: string[] = [];
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { jobs: [], job: runningJob('assess_patient_context', { phases: serverPhases('assess_patient_context', 'running') }) });
  await page.route(API_GLOB, async (route) => {
    const path = apiPath(route.request().url());
    if (path.startsWith('/plans/job-receipts/')) {
      receiptReads.push(path);
      return route.fulfill({ status: 404, contentType: 'application/json', body: '{}' });
    }
    if (path !== '/plans/jobs' || route.request().method() !== 'POST') return route.fallback();
    const body = JSON.parse(route.request().postData() ?? '{}');
    posts.push({ key: route.request().headers()['idempotency-key'] ?? '', body });
    if (posts.length === 1) {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ job_id: REUSED_JOB, status: 'succeeded', replayed: false, joined: false, reused: true, documents_not_attached: [] }) });
    }
    return route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ job_id: RUN_JOB, status: 'queued', replayed: false, joined: false, reused: false, documents_not_attached: [] }) });
  });
  await page.goto(`/dashboard/composer?patient_id=${PATIENT_ID}`);
  await expect(page.locator('#composer-history')).toBeVisible({ timeout: 20_000 });
  await page.locator('#composer-history').fill('Left total knee replacement twelve days ago, walking with a frame, pain four of ten on stairs, wound healed, no fever, lives with daughter on the second floor.');
  await page.locator('button[type=submit][form="composer-form"]').click();

  const notice = page.locator(`[data-reused-plan="${REUSED_JOB}"]`);
  await expect(notice).toBeVisible({ timeout: 20_000 });
  await expect(notice).toContainText('no new generation was run');
  await expect(page.locator('[data-reused-open]')).toHaveAttribute('href', new RegExp(`job_id=${REUSED_JOB}`));
  await expect(page.locator('[data-screen="progress"]')).toHaveCount(0);
  expect(receiptReads, 'a 200 reused answer is a receipt, not an unconfirmed request').toEqual([]);
  expect(posts[0].body.regenerate).toBeUndefined();

  await page.locator('[data-reused-regenerate]').click();
  await expect(page.locator('[data-screen="progress"]')).toBeVisible({ timeout: 20_000 });
  expect(posts).toHaveLength(2);
  expect(posts[1].body.regenerate).toBe(true);
  expect(posts[1].key).not.toBe(posts[0].key);
});

test('a second tab on the same patient joins the running generation and starts nothing new (C6)', async ({ browser }) => {
  const context = await browser.newContext();
  try {
    const running = runningJob('assess_patient_context', { phases: serverPhases('assess_patient_context', 'running') });
    const posts: Array<{ tab: string; key: string }> = [];
    const open = async (tab: string) => {
      const page = await context.newPage();
      await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
      await mockRehabApi(page, { jobs: [], job: running });
      await page.route(API_GLOB, async (route) => {
        const path = apiPath(route.request().url());
        if (path !== '/plans/jobs' || route.request().method() !== 'POST') return route.fallback();
        posts.push({ tab, key: route.request().headers()['idempotency-key'] ?? '' });
        // The first request admits the job; the patient's next one joins it.
        const body = posts.length === 1
          ? { job_id: RUN_JOB, status: 'queued', replayed: false }
          : { job_id: RUN_JOB, status: 'running', replayed: false, joined: true };
        return route.fulfill({ status: posts.length === 1 ? 202 : 200, contentType: 'application/json', body: JSON.stringify(body) });
      });
      await page.goto(`/dashboard/composer?patient_id=${PATIENT_ID}`);
      await expect(page.locator('#composer-history')).toBeVisible({ timeout: 20_000 });
      return page;
    };
    const first = await open('A');
    const second = await open('B');
    const words = 'Left total knee replacement twelve days ago, walking with a frame, pain four of ten on stairs, wound healed, no fever, lives with daughter on the second floor.';
    await first.locator('#composer-history').fill(words);
    await second.locator('#composer-history').fill(`${words} Also uses a stick outdoors.`);

    await first.locator('button[type=submit][form="composer-form"]').click();
    await expect(first.locator('[data-screen="progress"]')).toBeVisible({ timeout: 20_000 });

    await second.locator('button[type=submit][form="composer-form"]').click();
    // The second tab names the running job it joined and does not open a run of its own.
    const openIt = second.getByRole('link', { name: 'Open it' });
    await expect(openIt).toHaveAttribute('href', new RegExp(`job_id=${RUN_JOB}`), { timeout: 20_000 });
    await expect(second.locator('[data-screen="progress"]')).toHaveCount(0);
    await expect(second.locator('#composer-history')).toHaveValue(`${words} Also uses a stick outdoors.`);
    expect(posts.map((post) => post.tab)).toEqual(['A', 'B']);
    expect(posts[0].key).not.toBe(posts[1].key);
  } finally {
    await context.close();
  }
});
