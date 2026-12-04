import { test, expect, type Page } from '@playwright/test';
import { chooseOption } from './support/kit-select';
import { API_GLOB, apiPath, mockRehabApi, failedJob } from './fixtures/rehab-generation';

const CASE = 'Synthetic local test only: preserve this exact clinical body, byte for byte, through every retry of the same generation request. Қабул / Ўзбек / русский.';
const JOB = 'retryoldfailed0001';
const expectedBody = { patient_id: 42, patient_gender: null, case_history_text: CASE,
  document_id: null, output_language: null, clinician_language: 'en' };
type Capture = { key: string; body: Record<string, unknown> };

async function setup(page: Page, withHistory = false, language = 'en') {
  await page.addInitScript(lang => localStorage.setItem('myrehab_lang', lang), language);
  await mockRehabApi(page, { jobs: withHistory ? [0, 1, 2].map(i => ({ ...failedJob(), job_id: `previous-failure-${i}` })) : [], job: { ...failedJob(), job_id: JOB, created_at: '2026-09-06T09:36:00Z' } });
  const calls: Capture[] = [];
  let mode: 'unknown' | 'malformed' | 'accepted' = 'unknown';
  let release: (() => void) | undefined;
  let held = false;
  let reads = 0;
  await page.route(API_GLOB, async route => {
    const path = apiPath(route.request().url());
    if (path === `/plans/jobs/${JOB}`) reads++;
    if (path !== '/plans/jobs' || route.request().method() !== 'POST') return route.fallback();
    calls.push({ key: route.request().headers()['idempotency-key'], body: route.request().postDataJSON() });
    if (held) await new Promise<void>(resolve => { release = resolve; });
    if (mode === 'unknown') return route.abort('failed');
    return route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify(mode === 'malformed'
      ? { job_id: null, status: 'failed' }
      : { job_id: JOB, status: 'failed', replayed: true }) });
  });
  return { calls, mode: (value: typeof mode) => { mode = value; }, hold: () => { held = true; },
    release: () => release?.(), reads: () => reads };
}
async function composer(page: Page) {
  await page.goto('/dashboard/composer?patient_id=42');
  await expect(page.locator('#composer-history')).toBeVisible();
  await page.locator('#composer-history').fill(CASE);
}
const generate = (page: Page) => page.locator('button[type=submit][form="composer-form"]');
async function unknown(page: Page, state: Awaited<ReturnType<typeof setup>>, count: number) {
  await generate(page).click();
  await expect.poll(() => state.calls.length).toBe(count);
  await expect(page.locator('#composer-message')).toContainText('may already have been accepted');
  await expect(generate(page)).toBeEnabled();
}

test.describe('minimal generation retry receipt contract — local API fixtures, real Chrome', () => {
  test.setTimeout(120_000);
  for (const [language, label] of [
    ['en', 'Revise as a new case'], ['ru', 'Редактировать как новый случай'],
    ['uz', 'Yangi holat sifatida tahrirlash'], ['uz-Cyrl', 'Янги ҳолат сифатида таҳрирлаш'],
  ]) test(`failed-job history cannot cover the explicit retry controls in a short window: ${language}`, async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 617 });
    const state = await setup(page, true, language);
    state.mode('accepted');
    await composer(page);
    await generate(page).click();
    await expect(page).toHaveURL(new RegExp(`job_id=${JOB}`));
    await page.goto('/dashboard/composer?patient_id=42');
    const revise = page.getByRole('button', { name: label, exact: true });
    await expect(revise).toBeVisible();
    // The workspace's page loader is a transient full-screen overlay (min
    // 600ms after window.load); a one-shot elementFromPoint must not race it.
    await expect(page.locator('[data-uz-loader]')).toHaveCount(0);
    await revise.scrollIntoViewIfNeeded();
    const hit = await revise.evaluate(el => {
      const rect = el.getBoundingClientRect();
      const actual = document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2);
      return { receivesClick: el === actual || el.contains(actual), actual: actual?.outerHTML.slice(0, 250) };
    });
    expect(hit, JSON.stringify(hit)).toMatchObject({ receivesClick: true });
    await revise.click();
    await expect(generate(page)).toBeEnabled();
    await expect(page.locator('#composer-history')).toHaveValue(CASE);
    expect(state.calls).toHaveLength(1);
    const collisions = await page.locator('[data-rail-history] [data-rail-job]').evaluateAll(items => items.flatMap(item => {
      // The run's status line (it was an .rg-pill badge before the 2026-09-25 redesign).
      const pill = item.querySelector('[data-history-status]')?.getBoundingClientRect();
      const date = item.querySelector('[data-history-date]')?.getBoundingClientRect();
      return pill && date && pill.left < date.right && pill.right > date.left
        && pill.top < date.bottom && pill.bottom > date.top ? [item.textContent] : [];
    }));
    expect(collisions).toEqual([]);
  });
  test('lost response survives refresh; all seven original payload fields remain exact', async ({ page }) => {
    const state = await setup(page); await composer(page);
    await unknown(page, state, 1);
    expect(state.calls[0].body).toEqual(expectedBody);
    await page.reload(); await expect(page.locator('#composer-history')).toHaveValue(CASE);
    await unknown(page, state, 2);
    expect(state.calls[1].key).toBe(state.calls[0].key);
    expect(state.calls[1].body).toEqual(expectedBody);
  });
  test('A unknown then B unknown keeps A intent through refresh and fingerprints gender', async ({ page }) => {
    const state = await setup(page); await composer(page); await unknown(page, state, 1);
    await chooseOption(page.locator('#composer-sex'), 'female'); await unknown(page, state, 2);
    expect(state.calls[1].key).not.toBe(state.calls[0].key);
    expect(state.calls[1].body).toEqual({ ...expectedBody, patient_gender: 'female' });
    await chooseOption(page.locator('#composer-sex'), '');
    await expect.poll(() => page.evaluate(() => JSON.parse(sessionStorage.getItem('uzcure.intakeDraft') || '{}').gender)).toBe('');
    await page.reload(); await unknown(page, state, 3);
    expect(state.calls[2].key).toBe(state.calls[0].key);
  });
  test('malformed accepted response cannot complete or rotate the unresolved intent', async ({ page }) => {
    const state = await setup(page); state.mode('malformed'); await composer(page);
    await unknown(page, state, 1); await unknown(page, state, 2);
    expect(state.calls[1].key).toBe(state.calls[0].key);
  });
  test('two synchronous form submissions dispatch only once', async ({ page }) => {
    const state = await setup(page); state.hold(); await composer(page);
    await generate(page).evaluate(button => { const form = (button as HTMLButtonElement).form!; form.requestSubmit(); form.requestSubmit(); });
    await expect.poll(() => state.calls.length).toBe(1);
    await expect(generate(page)).toBeDisabled();
    for (const id of ['composer-patient', 'composer-sex', 'composer-language', 'composer-history'])
      await expect(page.locator(`#${id}`)).toBeDisabled();
    state.release();
    await expect(page.locator('#composer-message')).toContainText('may already have been accepted');
    expect(state.calls).toHaveLength(1);
  });
  test('terminal replay opens authoritative old job and requires explicit new case after restore', async ({ page }) => {
    const state = await setup(page); state.mode('accepted'); await composer(page);
    await page.evaluate(() => {
      (window as unknown as { observedFalseStart: boolean }).observedFalseStart = false;
      new MutationObserver(() => {
        if (document.querySelector('main#uz-main')?.textContent?.includes('Generation started'))
          (window as unknown as { observedFalseStart: boolean }).observedFalseStart = true;
      }).observe(document.body, { subtree: true, childList: true });
    });
    await generate(page).click();
    await expect(page).toHaveURL(new RegExp(`job_id=${JOB}`));
    await expect.poll(state.reads).toBeGreaterThan(0);
    expect(await page.evaluate(() => (window as unknown as { observedFalseStart: boolean }).observedFalseStart)).toBe(false);
    await page.goto('/dashboard/composer?patient_id=42');
    await expect(page.locator('#composer-history')).toHaveValue(CASE);
    await expect(generate(page)).toBeDisabled();
    for (const id of ['composer-patient', 'composer-sex', 'composer-language', 'composer-history'])
      await expect(page.locator(`#${id}`)).toBeDisabled();
    await expect(page.getByText('An unsent case history for this patient was restored in this tab.', { exact: true })).toHaveCount(0);
    await expect(page.getByRole('link', { name: 'Open the submitted job', exact: true })).toHaveAttribute('href', `/dashboard/composer?job_id=${JOB}`);
    await page.reload(); await expect(generate(page)).toBeDisabled();
    expect(state.calls).toHaveLength(1);
    await page.getByRole('button', { name: 'Revise as a new case', exact: true }).click();
    await expect(page.locator('#composer-history')).toHaveValue(CASE);
    await generate(page).click(); await expect.poll(() => state.calls.length).toBe(2);
    expect(state.calls[1].key).not.toBe(state.calls[0].key);
    expect(state.calls[1].body).toEqual(expectedBody);
  });
  test('legacy pending single-slot key migrates, and only its valid receipt completes it', async ({ page }) => {
    const state = await setup(page); await composer(page);
    await page.evaluate(async payload => {
      const canonical = JSON.stringify(Object.fromEntries(Object.keys(payload).sort().map(key => [key, payload[key as keyof typeof payload]])));
      const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(canonical));
      const fingerprint = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('');
      sessionStorage.setItem('uzcure.generationIntent', JSON.stringify({ scope: '1:qa', fingerprint, key: 'legacy-pending-intent-12345' }));
    }, expectedBody);
    await unknown(page, state, 1); expect(state.calls[0].key).toBe('legacy-pending-intent-12345');
    state.mode('accepted'); await generate(page).click(); await expect(page).toHaveURL(new RegExp(`job_id=${JOB}`));
    expect(await page.evaluate(() => sessionStorage.getItem('uzcure.generationIntent'))).toBeNull();
  });
  test('foreign-scope submitted draft never becomes editable unsent case', async ({ page }) => {
    const state = await setup(page);
    await page.addInitScript(({ history, job }) => {
      sessionStorage.setItem('uzcure.intakeDraft', JSON.stringify({ patientId: 42, scope: 'other-doctor:other-clinic', history, gender: '', language: '',
        submittedJobId: job, submittedScope: 'other-doctor:other-clinic' }));
    }, { history: CASE, job: JOB });
    await page.goto('/dashboard/composer?patient_id=42');
    await expect(page.locator('#composer-history')).toBeVisible();
    await expect(page.locator('#composer-history')).toHaveValue('');
    await expect(page.getByText('An unsent case history for this patient was restored in this tab.', { exact: true })).toHaveCount(0);
    expect(state.calls).toHaveLength(0);
  });
  test('blocked intent storage retains unresolved same-mount intent without claiming refresh persistence', async ({ page }) => {
    const state = await setup(page); await composer(page);
    await page.evaluate(() => {
      const get = Storage.prototype.getItem, set = Storage.prototype.setItem, remove = Storage.prototype.removeItem;
      Storage.prototype.getItem = function(key) { if (this === sessionStorage && key.startsWith('uzcure.generationIntent')) throw new Error('test blocked intent storage'); return get.call(this, key); };
      Storage.prototype.setItem = function(key, value) { if (this === sessionStorage && key.startsWith('uzcure.generationIntent')) throw new Error('test blocked intent storage'); return set.call(this, key, value); };
      Storage.prototype.removeItem = function(key) { if (this === sessionStorage && key.startsWith('uzcure.generationIntent')) throw new Error('test blocked intent storage'); return remove.call(this, key); };
    });
    await unknown(page, state, 1); await unknown(page, state, 2);
    expect(state.calls[1].key).toBe(state.calls[0].key);
  });
});
