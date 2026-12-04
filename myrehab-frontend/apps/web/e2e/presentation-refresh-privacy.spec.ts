/* A failed translation refresh says why and what to do. The engine's `retryable` and `name_words` are mocked. */
import { expect, test, type Page } from '@playwright/test';
import { PLAN_JOB, mockRehabApi, planJob } from './fixtures/rehab-generation';
import { syntheticPlanReview } from './fixtures/review-contract';

const MASTER = 'a'.repeat(64);
const PRIVACY = 'PRESENTATION_REFRESH_PRIVACY_REFUSED';

function staleJob(withSentences = false) {
  const copied = structuredClone(planJob().result);
  const result = { ...copied, __meta: copied.__meta as Record<string, unknown> };
  result.__meta = { ...result.__meta, presentation: {
    contract_version: 'clinical_master/1', scope: 'plan_body', master_revision: MASTER, presentation_revision: 'b'.repeat(64),
    requested_language: 'ru', displayed_language: 'ru', requested_view_language: 'ru', requested_state: 'READY', view_state: 'STALE',
    authority: 'doctor_edit', editable: false, available_languages: ['uz', 'uz-cyrl'],
    locale_states: { en: 'READY', ru: 'STALE', uz: 'STALE', 'uz-cyrl': 'STALE' },
    not_ready: { state: 'NOT_READY', language: 'ru', view_state: 'STALE', reason: null,
      ...(withSentences ? { sentences: [{ path: 'red_flags.0', text: 'Synthetic held sentence', source_text: 'Synthetic source' }] } : {}) },
    fallback: null, refresh: { eligible: false, reason: 'PRESENTATIONS_CURRENT' },
  } };
  return planJob({ result, review: syntheticPlanReview(result, { revision: 0 }), output_language: 'ru' });
}

function operation(extra: Record<string, unknown>) {
  return { operation_id: 'op-1', job_id: PLAN_JOB, master_revision: MASTER, status: 'failed', calls_recorded: 0, max_calls: 4,
    deadline_at: '2030-01-01T00:00:00Z', cost_usd: null, cost_is_partial: false, error_code: null, retryable: false, name_words: [], ...extra };
}

async function open(page: Page, record: Record<string, unknown>, withSentences = false) {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  const job = staleJob(withSentences);
  await mockRehabApi(page, { job });
  await page.route(`**/plans/jobs/${PLAN_JOB}?*`, route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(job) }));
  const posts: Array<{ key: string | undefined; body: string | null }> = [];
  await page.route(`**/plans/jobs/${PLAN_JOB}/presentations/refresh*`, route => {
    if (route.request().method() === 'POST') {
      posts.push({ key: route.request().headers()['idempotency-key'], body: route.request().postData() });
      return route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify(operation({ status: 'queued', error_code: null })) });
    }
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(record) });
  });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}&presentation_language=ru`);
  await expect(page.locator('[data-plan-not-ready]')).toBeVisible();
  return posts;
}

test('privacy refusal names the word, links the patient and Try again posts once with a new key', async ({ page }) => {
  const posts = await open(page, operation({ error_code: PRIVACY, retryable: true, name_words: ['Stroke'] }));
  const box = page.locator('[data-presentation-refresh-privacy]');
  await expect(box).toContainText('(Stroke)');
  await expect(page.locator('[data-presentation-refresh-patient]')).toHaveText('Open patient record');
  await expect(page.locator('[data-presentation-refresh-generate]')).toHaveCount(0);
  await page.getByRole('button', { name: 'Try again', exact: true }).click();
  await expect.poll(() => posts.length).toBe(1);
  expect(posts[0].key).toMatch(/^[0-9a-f-]{36}$/);
  expect(JSON.parse(posts[0].body ?? '{}')).toEqual({ expected_master_revision: MASTER });
});

test('a non-retryable privacy refusal has no Try again', async ({ page }) => {
  await open(page, operation({ error_code: PRIVACY, retryable: false, name_words: ['Stroke'] }));
  await expect(page.locator('[data-presentation-refresh-privacy]')).toContainText('Stroke');
  await expect(page.locator('[data-presentation-refresh]')).toContainText('cannot be translated again');
  await expect(page.locator('[data-presentation-refresh-generate]')).toHaveAttribute('href', /\/dashboard\/composer\?patient_id=\d+/);
  await expect(page.getByRole('button', { name: 'Try again' })).toHaveCount(0);
});

test('an older record without name_words or retryable still renders', async ({ page }) => {
  const { name_words: _w, retryable: _r, ...old } = operation({ error_code: PRIVACY });
  await open(page, old);
  await expect(page.locator('[data-presentation-refresh-privacy]')).toContainText('personal detail');
  await expect(page.getByRole('button', { name: 'Try again' })).toHaveCount(0);
});

test('a stale view beside a succeeded refresh of its revision reloads once, never in a loop', async ({ page }) => {
  let loads = 0;
  page.on('load', () => { loads += 1; });
  await open(page, operation({ status: 'succeeded', calls_recorded: 2 }));
  await expect.poll(() => loads).toBe(2);
  await page.waitForTimeout(3000);
  expect(loads).toBe(2);
});

test('another failure code tells the doctor what happens next', async ({ page }) => {
  await open(page, operation({ error_code: 'PRESENTATION_REFRESH_DEADLINE' }));
  await expect(page.locator('[data-presentation-refresh]')).toContainText('cannot be translated again');
  await expect(page.locator('[data-presentation-refresh-generate]')).toHaveText('Generate a new plan');
  await expect(page.locator('[data-presentation-refresh-privacy]')).toHaveCount(0);
});

test('an expired operation points to a new plan', async ({ page }) => {
  await open(page, operation({ status: 'expired' }));
  await expect(page.locator('[data-presentation-refresh]')).toContainText('cannot be translated again');
  await expect(page.locator('[data-presentation-refresh-generate]')).toBeVisible();
});

for (const status of ['failed', 'expired']) test(`${status} with held sentences to confirm never says generate a new plan`, async ({ page }) => {
  await open(page, operation({ status, error_code: 'PRESENTATION_REFRESH_DEADLINE' }), true);
  await expect(page.locator('[data-presentation-refresh]')).toContainText('Confirm the held sentences below');
  await expect(page.locator('[data-presentation-refresh-generate]')).toHaveCount(0);
  await expect(page.locator('[data-presentation-refresh]')).not.toContainText('cannot be translated again');
});

test('retryable privacy refusal tells the doctor to fix the name first, and Try again hides while unreadable', async ({ page }) => {
  await open(page, operation({ error_code: PRIVACY, retryable: true, name_words: ['Stroke'] }));
  await expect(page.locator('[data-presentation-refresh-retry-hint]')).toContainText("correct it in the patient record first");
  await page.route(`**/plans/jobs/${PLAN_JOB}/presentations/refresh*`, route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"x":1}' }));
  await page.getByRole('button', { name: 'Try again', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Check translation status' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Try again' })).toHaveCount(0);
});
