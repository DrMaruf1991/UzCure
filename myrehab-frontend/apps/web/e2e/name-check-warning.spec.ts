/* The composer asks POST /plans/jobs/name-check before it submits. Case words
 * that match the patient's name are listed and the doctor chooses; any failure
 * of the check submits normally. Synthetic cases only. */
import { expect, test } from '@playwright/test';

import { PATIENT_ID, jobRecord, serveJobRecord } from './fixtures/job-records';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const CASE = 'Patient: 64-year-old man.\nSynthetic case: subacute ankle pain after a fall, walks 200 m with a stick, goal: return to stairs at home independently, no red flags reported.';

async function open(page: import('@playwright/test').Page, check: { status: number; body?: unknown } | 'abort') {
  const job = jobRecord('queued');
  const calls = { check: 0, generate: 0 };
  await serveJobRecord(page, job, async (route, path, method) => {
    if (method !== 'POST') return false;
    if (path === '/plans/jobs/name-check') {
      calls.check += 1;
      if (check === 'abort') await route.abort();
      else await route.fulfill({ status: check.status, contentType: 'application/json', body: JSON.stringify(check.body ?? {}) });
      return true;
    }
    if (path !== '/plans/jobs') return false;
    calls.generate += 1;
    await route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ job_id: job.job_id, status: 'queued' }) });
    return true;
  });
  await page.goto(`${basePath}/dashboard/composer?patient_id=${PATIENT_ID}`);
  await page.locator('#composer-history').fill(CASE);
  return { job, calls };
}
const submit = (page: import('@playwright/test').Page) => page.locator('button[type=submit][form="composer-form"]').click();

test('matching words warn, focus the warning, and Submit anyway posts once without a second check', async ({ page }) => {
  const { job, calls } = await open(page, { status: 200, body: { words: ['Ankle', 'Rehab'] } });
  await submit(page);
  const warning = page.locator('[data-name-words]');
  await expect(warning).toContainText('Ankle, Rehab');
  await expect(warning).toBeFocused();
  expect(calls).toEqual({ check: 1, generate: 0 });
  await warning.locator('[data-name-words-submit]').click();
  await expect(page).toHaveURL(new RegExp(`job_id=${job.job_id}`));
  expect(calls).toEqual({ check: 1, generate: 1 });
});

test('Edit case dismisses the warning, and the next submit checks again', async ({ page }) => {
  const { calls } = await open(page, { status: 200, body: { words: ['Ankle'] } });
  await submit(page);
  await expect(page.locator('[data-name-words]')).toBeVisible();
  await page.locator('[data-name-words-edit]').click();
  await expect(page.locator('[data-name-words]')).toHaveCount(0);
  await expect(page.locator('#composer-history')).toBeFocused();
  await submit(page);
  await expect(page.locator('[data-name-words]')).toBeVisible();
  expect(calls).toEqual({ check: 2, generate: 0 });
});

test('no matching words post directly', async ({ page }) => {
  const { job, calls } = await open(page, { status: 200, body: { words: [] } });
  await submit(page);
  await expect(page).toHaveURL(new RegExp(`job_id=${job.job_id}`));
  await expect(page.locator('[data-name-words]')).toHaveCount(0);
  expect(calls).toEqual({ check: 1, generate: 1 });
});

for (const [label, check] of [
  ['500', { status: 500 }],
  ['404 on an older backend', { status: 404 }],
  ['a malformed body', { status: 200, body: { words: 'Ankle' } }],
  ['a network failure', 'abort'],
] as const) {
  test(`a failed check (${label}) posts directly with no warning`, async ({ page }) => {
    const { job, calls } = await open(page, check);
    await submit(page);
    await expect(page).toHaveURL(new RegExp(`job_id=${job.job_id}`));
    await expect(page.locator('[data-name-words]')).toHaveCount(0);
    expect(calls).toEqual({ check: 1, generate: 1 });
  });
}

test('Submit anyway keeps the label-line decision that raised the warning', async ({ page }) => {
  const job = jobRecord('queued');
  const keys = ['case_history#1#0123456789abcdef0123'];
  const posts: Array<Record<string, unknown>> = [];
  await serveJobRecord(page, job, async (route, path, method) => {
    if (method !== 'POST') return false;
    if (path === '/plans/jobs/name-check') {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ words: ['Ankle'] }) });
      return true;
    }
    if (path !== '/plans/jobs') return false;
    const body = route.request().postDataJSON() as Record<string, unknown>;
    posts.push(body);
    if (!body.withhold_ambiguous_label_lines) {
      await route.fulfill({ status: 422, contentType: 'application/json', body: JSON.stringify({
        success: false,
        error: { code: 'PATIENT_LABEL_AMBIGUOUS', message: 'PATIENT_LABEL_AMBIGUOUS: 1 line(s) begin with a patient label', details: [{ source_id: 'case_history', line: 1, key: keys[0] }] },
      }) });
    } else {
      await route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ job_id: job.job_id, status: 'queued' }) });
    }
    return true;
  });
  await page.goto(`${basePath}/dashboard/composer?patient_id=${PATIENT_ID}`);
  await page.locator('#composer-history').fill(CASE);
  await submit(page);
  await page.locator('[data-name-words-submit]').click();
  await page.locator('[data-label-lines-withhold]').click();
  await page.locator('[data-name-words-submit]').click();
  await expect(page).toHaveURL(new RegExp(`job_id=${job.job_id}`));
  expect(posts).toHaveLength(2);
  expect(posts[1].withhold_ambiguous_label_lines).toEqual(keys);
});
