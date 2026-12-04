import { expect, test } from '@playwright/test';
import { PLAN_JOB, mockRehabApi, planJob } from './fixtures/rehab-generation';
import { syntheticPlanReview } from './fixtures/review-contract';

const languages = ['en', 'ru', 'uz', 'uz-cyrl'] as const;
const marker = { en: 'Synthetic English view', ru: 'Синтетический русский вид', uz: 'Sunʼiy lotin koʻrinishi', 'uz-cyrl': 'Сунъий кирилл кўриниши' };

function publicJob(input: string, selected: keyof typeof marker, state = 'READY', wrong = false) {
  const actual = wrong ? (selected === 'en' ? 'ru' : 'en') : selected;
  const copied = structuredClone(planJob().result);
  const result = { ...copied, __meta: copied.__meta as Record<string, unknown> };
  result.plan_metadata.diagnosis_short = marker[actual];
  result.__meta = { ...result.__meta, presentation: {
    contract_version: 'clinical_master/1', scope: 'plan_body', master_revision: 'a'.repeat(64),
    presentation_revision: 'b'.repeat(64), requested_language: input, displayed_language: actual,
    // Deliberately wrong metadata cannot replace the actual route selection.
    requested_view_language: actual, requested_state: 'READY', view_state: state,
    authority: 'generated', editable: state === 'READY', available_languages: state === 'READY' ? languages : languages.filter(x => x !== selected),
    locale_states: Object.fromEntries(languages.map(x => [x, x === selected ? state : 'READY'])),
    not_ready: state === 'READY' ? null : { state: 'NOT_READY', language: selected, view_state: state, reason: null },
    fallback: null, refresh: { eligible: false, reason: 'PRESENTATIONS_CURRENT' },
  } };
  // Refusal fixture intentionally keeps a body to prove the frontend withholds
  // even a bad producer. Actual backend refuses with no clinical body.
  const review = syntheticPlanReview(result, { revision: 0 });
  return planJob({ result, review, output_language: actual });
}

/* OWNER-REQUIREMENTS 1: a plan requested in ru, uz or uz-Cyrl is never served in English, not on an explicit
   request: such a plan offers its three languages; an English plan offers all four. */
const offeredFor = (input: string) => languages.filter(language => input === 'en' || language !== 'en');

for (const input of languages) test(`${input}: every offered choice uses one GET each and no generation`, async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { job: publicJob(input, input) });
  const reads: string[] = [];
  const writes: string[] = [];
  page.on('request', request => {
    if (request.url().includes('/plans/') && request.method() !== 'GET') writes.push(request.url());
  });
  await page.route(`**/plans/jobs/${PLAN_JOB}*`, route => {
    const selected = new URL(route.request().url()).searchParams.get('presentation_language') as keyof typeof marker | null;
    if (selected) reads.push(selected);
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(publicJob(input, selected ?? input)) });
  });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await expect(page.locator('[data-plan-layout="document"]')).toBeVisible();
  if (input !== 'en') await expect(page.locator('[data-presentation-language="en"]')).toHaveCount(0);
  for (const language of offeredFor(input)) {
    const choice = page.locator(`[data-presentation-language="${language}"]`);
    await expect(choice).toBeVisible();
    await expect(choice).toBeEnabled();
    const count = reads.length;
    await choice.click();
    await expect(page.locator('[data-plan-layout="document"]')).toBeVisible();
    await expect(page.locator(`[data-presentation-language="${language}"]`)).toHaveAttribute('aria-pressed', 'true');
    await expect(page.getByText(marker[language], { exact: true }).first()).toBeVisible();
    await expect.poll(() => reads.length).toBe(count + 1);
    expect(reads.at(-1)).toBe(language);
  }
  expect(reads).toEqual(offeredFor(input));
  expect(writes).toEqual([]);
});

for (const state of ['MISSING', 'UNVERIFIED', 'STALE', 'INVALID', 'WRONG_LANGUAGE']) test(`explicit English ${state} withholds body and approval`, async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  const job = publicJob('ru', 'en', state === 'WRONG_LANGUAGE' ? 'READY' : state, state === 'WRONG_LANGUAGE');
  await mockRehabApi(page, { job });
  await page.route(`**/plans/jobs/${PLAN_JOB}*`, route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(job) }));
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}&presentation_language=en`);
  await expect(page.locator('[data-plan-not-ready="en"]')).toBeVisible();
  await expect(page.locator('[data-plan-layout="document"]')).toHaveCount(0);
  await expect(page.locator('[data-bar-action="approve"]')).toBeDisabled();
  for (const language of offeredFor('ru')) await expect(page.locator(`[data-presentation-language="${language}"]`)).toBeVisible();
  await expect(page.locator('[data-presentation-language="en"]')).toHaveCount(0);
});

test('BCP47 script alias is canonicalized in the one public GET', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { job: publicJob('ru', 'ru') });
  const reads: string[] = [];
  await page.route(`**/plans/jobs/${PLAN_JOB}*`, route => {
    const selected = new URL(route.request().url()).searchParams.get('presentation_language');
    if (selected) reads.push(selected);
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(publicJob('ru', selected ? 'uz-cyrl' : 'ru')) });
  });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await expect(page.locator('[data-plan-layout="document"]')).toBeVisible();
  await page.evaluate(job => history.pushState(null, '', `?job_id=${job}&presentation_language=uz-Cyrl`), PLAN_JOB);
  await expect(page.locator('[data-plan-layout="document"]')).toBeVisible();
  await expect(page.locator('[data-plan-displayed-language]')).toHaveAttribute('data-plan-displayed-language', 'uz-cyrl');
  expect(reads).toEqual(['uz-cyrl']);
});

test('a withheld view preserves server-authorized revision-bound refresh without exposing editors', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  const job = publicJob('ru', 'en', 'STALE');
  const presentation = (job.result.__meta as Record<string, unknown>).presentation as Record<string, unknown>;
  presentation.authority = 'doctor_edit';
  presentation.refresh = { eligible: true, reason: null };
  await mockRehabApi(page, { job });
  await page.route(`**/plans/jobs/${PLAN_JOB}?*`, route => route.fulfill({
    status: 200, contentType: 'application/json', body: JSON.stringify(job),
  }));
  await page.route(`**/plans/jobs/${PLAN_JOB}/presentations/refresh?*`, route => route.fulfill({
    status: 200, contentType: 'application/json', body: 'null',
  }));
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}&presentation_language=en`);
  await expect(page.locator('[data-plan-not-ready="en"]')).toBeVisible();
  await expect(page.locator('[data-plan-edit-diagnosis]')).toHaveCount(0);
  await expect(page.locator('[data-bar-action="approve"]')).toBeDisabled();
  await expect(page.locator('[data-presentation-refresh]').getByRole('button', { name: 'Prepare plan translations', exact: true })).toBeEnabled();
});

for (const carrier of ['result', 'job']) test(`contradictory ${carrier} output language withholds a metadata-ready body`, async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  const job = publicJob('ru', 'en');
  if (carrier === 'job') job.output_language = 'ru';
  else (job.result as Record<string, unknown>).output_language = 'ru';
  await mockRehabApi(page, { job });
  await page.route(`**/plans/jobs/${PLAN_JOB}?*`, route => route.fulfill({
    status: 200, contentType: 'application/json', body: JSON.stringify(job),
  }));
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}&presentation_language=en`);
  await expect(page.locator('[data-plan-not-ready="en"]')).toBeVisible();
  await expect(page.locator('[data-plan-layout="document"]')).toHaveCount(0);
  await expect(page.locator('[data-bar-action="approve"]')).toBeDisabled();
});

/* Astra R3 / A-05 (live f14396c): every switch between READY languages first rendered a false not-ready state
   (INVALID «refused by its checks», or the previous language's UNVERIFIED) for 140-750 ms and issued the
   presentations/refresh GET twice, because the screen judged the PREVIOUS read against the NEW url. Each read is
   judged against the language it was asked for. The read is held 800 ms so the stale window is observable. */
test('a language switch never shows a false not-ready state while the next read is in flight', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { job: publicJob('ru', 'ru') });
  const refreshes: string[] = [];
  page.on('request', request => { if (request.url().includes('/presentations/refresh')) refreshes.push(request.url()); });
  await page.route(`**/plans/jobs/${PLAN_JOB}*`, async route => {
    const selected = new URL(route.request().url()).searchParams.get('presentation_language') as keyof typeof marker | null;
    if (selected) await new Promise(resolve => setTimeout(resolve, 800));
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(publicJob('ru', selected ?? 'ru')) });
  });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await expect(page.locator('[data-plan-layout="document"]')).toBeVisible();
  for (const language of ['uz-cyrl', 'ru', 'uz'] as const) {
    await page.evaluate(() => {
      const seen: string[] = [];
      (window as unknown as { __notReady: string[] }).__notReady = seen;
      const record = () => document.querySelectorAll('[data-plan-not-ready]').forEach(node => seen.push(node.getAttribute('data-plan-not-ready') ?? ''));
      new MutationObserver(record).observe(document.body, { subtree: true, childList: true, attributes: true });
      record();
    });
    const before = refreshes.length;
    await page.locator(`[data-presentation-language="${language}"]`).click();
    await expect(page.getByText(marker[language], { exact: true }).first()).toBeVisible();
    expect(await page.evaluate(() => (window as unknown as { __notReady: string[] }).__notReady)).toEqual([]);
    expect(refreshes.length - before, 'no presentation refresh read for a switch of the same master').toBe(0);
  }
});
