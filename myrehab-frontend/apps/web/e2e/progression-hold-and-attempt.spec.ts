import { readFileSync } from 'node:fs';
import { expect, test } from '@playwright/test';

import { mockRehabApi, RUN_JOB, runningJob } from './fixtures/rehab-generation';

/* HERMETIC GUARDS for the progression screen, from the job record's typed fields:
   - Fable LOW-1: a queued job whose wait the engine classes `internal`
     (UNEXPECTED_ERROR, SETTINGS_UNAVAILABLE: this service's own fault) must
     not say "Waiting for the AI service"; `transient` still does, and
     `operator_hold` keeps its own copy (engine jobs/ai_service_wait.hold_class).
   - R18: the time the plan was requested and the time the CURRENT attempt
     started are different facts; a third attempt's start is not "Started". */
const LANGS = ['en', 'ru', 'uz', 'uz-Cyrl'] as const;
const words = (lang: string): Record<string, string> => JSON.parse(readFileSync(`src/locales/${lang}.json`, 'utf8'));

const waiting = (code: string, holdClass: string) => runningJob('waiting_for_ai_service', {
  status: 'queued', liveness: 'stuck', attempt_count: 2,
  wait: { code, hold_class: holdClass, heals_by_waiting: holdClass === 'transient', waits: 3, retry_at: null, authority: null },
});

for (const lang of LANGS) {
  test(`an internal hold is stated as an internal fault, never as the AI service: ${lang}`, async ({ page }) => {
    const w = words(lang);
    await page.addInitScript((value) => localStorage.setItem('uzcure.lang', value), lang);
    await mockRehabApi(page, { job: waiting('UNEXPECTED_ERROR', 'internal') });
    await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
    const notice = page.locator('[data-progression-waiting]');
    await expect(notice).toBeVisible({ timeout: 30_000 });
    await expect(notice).toHaveAttribute('data-progression-hold-class', 'internal');
    await expect(notice).toContainText(w['prog.hold.internal.title']);
    await expect(notice).toContainText(w['prog.hold.internal.body']);
    const main = page.locator('main');
    for (const key of ['prog.line.waiting', 'prog.waiting.title', 'prog.waiting.body', 'prog.badge.waiting']) await expect(main).not.toContainText(w[key]);
  });
}

test('a transient wait still says the AI service, and an operator hold keeps its own words', async ({ page }) => {
  const w = words('en');
  await mockRehabApi(page, { job: waiting('PROVIDER_TIMEOUT', 'transient') });
  await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
  await expect(page.locator('[data-progression-waiting="ai_service"]')).toContainText(w['prog.waiting.title']);
  await page.unrouteAll({ behavior: 'ignoreErrors' });
  await mockRehabApi(page, { job: waiting('SETTINGS_REFUSED_BY_OPERATOR', 'operator_hold') });
  await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
  const notice = page.locator('[data-progression-waiting]');
  await expect(notice).toContainText(w['prog.hold.operator.title']);
  await expect(notice).toHaveAttribute('data-progression-hold-class', 'operator_hold');
});

for (const lang of LANGS) {
  test(`the request time and the current attempt's start are separate facts: ${lang}`, async ({ page }) => {
    const run = (await import('../src/lib/plan-run-copy')).planRunCopy[lang];
    await page.addInitScript((value) => localStorage.setItem('uzcure.lang', value), lang);
    const requested = '2026-10-07T11:05:41.906707+00:00';
    const attempt = '2026-10-07T11:09:02.434670+00:00';
    await mockRehabApi(page, {
      job: runningJob('author_grounded_rehabilitation_plan', {
        created_at: requested, started_at: attempt, attempt_count: 3,
        timing: { contract_version: 'generation-timing/1.0.0', clock_origin: 'durable_server_admission', admitted_at: requested, first_dispatch_at: '2026-10-07T11:08:15.265316+00:00', current_attempt_started_at: attempt },
      }),
    });
    await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
    const requestedFact = page.locator('[data-run-fact="requested"]');
    await expect(requestedFact).toBeVisible({ timeout: 30_000 });
    await expect(requestedFact).toHaveAttribute('data-run-fact-at', requested);
    await expect(requestedFact).toContainText(run.factRequested);
    const attemptFact = page.locator('[data-run-fact="attempt"]');
    await expect(attemptFact).toHaveAttribute('data-run-fact-at', attempt);
    await expect(attemptFact).toContainText(run.factAttemptStarted);
    await expect(page.locator('[data-run-fact="started"]')).toHaveCount(0);
  });
}

test('a first attempt states one start, after the request', async ({ page }) => {
  const run = (await import('../src/lib/plan-run-copy')).planRunCopy.en;
  await mockRehabApi(page, { job: runningJob('author_grounded_rehabilitation_plan', { attempt_count: 1 }) });
  await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
  await expect(page.locator('[data-run-fact="requested"]')).toHaveAttribute('data-run-fact-at', '2026-09-05T09:00:00Z', { timeout: 30_000 });
  await expect(page.locator('[data-run-fact="started"]')).toContainText(run.factStarted);
  await expect(page.locator('[data-run-fact="attempt"]')).toHaveCount(0);
});
