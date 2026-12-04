import { writeFileSync } from 'node:fs';
import { expect, test } from '@playwright/test';
import { credentialsFor } from './support/workspace-menu';

/* LIVE W4 check on the deployed STAGING web: switching a saved plan's language
 * through the plan's own language controls shows the persisted presentation in
 * that language, of the same canonical English master, and starts no
 * generation, no refresh and no other write.
 *
 * A PASS MEANS THE BEHAVIOUR WAS EXERCISED (independent audit ASTRA-R4-02). The
 * earlier version passed with zero jobs: an empty job list made "no writes" and
 * "no failed reads" trivially true, and the plan visits were conditional. Now:
 *   - no readable succeeded job, or none with two ready presentations, is an
 *     explicit NO COVERAGE failure, never a pass;
 *   - the doctor clicks the real presentation controls in the composer
 *     ([data-presentation-language]); each click must display exactly that
 *     language ([data-plan-displayed-language]) of exactly the canonical
 *     master the server read stated ([data-plan-master-revision]);
 *   - the exercised count must equal the ready languages, at least two;
 *   - any non-GET request to the plan API (a generation or refresh POST, an
 *     edit) fails the run.
 * The provider-call and usage-ledger counts are read from the database by the
 * operator before and after the run (read-only aggregates) and must not move.
 *   PLAYWRIGHT_BASE_URL=https://staging.uzcure.com
 *   NEXT_PUBLIC_API_BASE_URL=https://api-staging.uzcure.com/api
 *   UZCURE_NETWORK_ALLOW=staging.uzcure.com,api-staging.uzcure.com
 *   UZCURE_TEST_DOCTOR_PHONE / UZCURE_TEST_DOCTOR_PASSWORD
 *     (staging has no demo account and none is invented: without them the spec is skipped)
 *   SWITCH_OUT=/evidence/switch.json
 * Proven offline (no browser, no network) by scripts/test-language-switch-coverage.cjs. */
const LIVE = process.env.PLAYWRIGHT_BASE_URL ?? '';
const API = (process.env.NEXT_PUBLIC_API_BASE_URL ?? '').replace(/\/$/, '');
/* STAGING ONLY (owner, 2026-10-09: work and verify on staging, never preview). */
test.skip(!/^https:\/\/staging\.uzcure\.com\/?$/.test(LIVE) || API !== 'https://api-staging.uzcure.com/api',
  'LIVE staging only (PLAYWRIGHT_BASE_URL=https://staging.uzcure.com, NEXT_PUBLIC_API_BASE_URL=https://api-staging.uzcure.com/api)');
const DOCTOR = credentialsFor('doctor');
test.skip(!DOCTOR, 'no credentials in UZCURE_TEST_DOCTOR_PHONE/_PASSWORD; no demo account is invented');

const PLAN_LANGUAGES = ['en', 'ru', 'uz', 'uz-cyrl'] as const;
/* Jobs read to find one to exercise; reads only, paced. */
const MAX_CANDIDATES = 20;

type Shown = { displayed_language?: string; master_revision?: string; available_languages?: string[] };

test('a language switch reads the persisted presentations and starts nothing', async ({ page }) => {
  test.setTimeout(600_000);
  const writes: string[] = [];
  page.on('request', request => {
    const url = new URL(request.url());
    if (request.method() !== 'GET' && url.pathname.startsWith('/api/plans')) writes.push(`${request.method()} ${url.pathname}`);
  });
  /* The real password sign-in (POST /auth/login), as e2e/support/workspace-session.ts does. */
  await page.goto('/login');
  const signedIn = await page.evaluate(async ({ endpoint, phone, password }) => {
    const response = await fetch(`${endpoint}/auth/login`, { method: 'POST', credentials: 'include',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' }, body: JSON.stringify({ phone, password }) });
    return response.status;
  }, { endpoint: API, ...DOCTOR! });
  expect(signedIn, 'credentialed doctor sign-in').toBe(200);
  const list = await page.request.get(`${API}/plans/jobs?limit=50`);
  expect(list.status(), 'job list read').toBe(200);
  const jobs = ((await list.json()) as { items: Array<{ job_id: string; status: string }> }).items.filter(job => job.status === 'succeeded');
  expect(jobs.length > 0, 'NO COVERAGE: this doctor can read no succeeded plan; the language switch was not exercised').toBe(true);

  /* The server's own read names the canonical master and its ready languages. */
  let target: { jobId: string; revision: string; ready: string[] } | null = null;
  for (const job of jobs.slice(0, MAX_CANDIDATES)) {
    const response = await page.request.get(`${API}/plans/jobs/${job.job_id}?presentation_language=en`);
    expect(response.status(), `read of ${job.job_id.slice(0, 8)}`).toBe(200);
    const shown = ((await response.json()) as { result?: { __meta?: { presentation?: Shown } } }).result?.__meta?.presentation;
    const ready = (shown?.available_languages ?? []).filter(language => (PLAN_LANGUAGES as readonly string[]).includes(language));
    if (shown?.master_revision && ready.length >= 2) {
      target = { jobId: job.job_id, revision: shown.master_revision, ready };
      break;
    }
    await page.waitForTimeout(250);
  }
  expect(target !== null, 'NO COVERAGE: no succeeded plan has two ready presentations; the language switch was not exercised').toBe(true);
  const { jobId, revision, ready } = target!;

  await page.goto(`/dashboard/composer?job_id=${encodeURIComponent(jobId)}`);
  const panel = page.locator('[data-plan-presentation]');
  await panel.waitFor({ timeout: 30_000 });
  expect(await panel.getAttribute('data-plan-master-revision'), 'the composer shows the master the server read named').toBe(revision);

  const rows: Array<Record<string, unknown>> = [];
  let exercised = 0;
  for (const language of ready) {
    await page.locator(`[data-presentation-language="${language}"]`).click();
    await page.locator(`[data-plan-presentation][data-plan-displayed-language="${language}"]`).waitFor({ timeout: 30_000 });
    const displayed = await panel.getAttribute('data-plan-displayed-language');
    const shownRevision = await panel.getAttribute('data-plan-master-revision');
    rows.push({ job: jobId.slice(0, 8), asked: language, displayed, revision_equal: shownRevision === revision });
    expect(displayed, `asked ${language}`).toBe(language);
    expect(shownRevision, `the ${language} presentation is of the canonical master`).toBe(revision);
    exercised += 1;
  }
  const summary = { job: jobId.slice(0, 8), ready: ready.length, exercised, writes };
  console.log(`[switch] ${JSON.stringify(summary)}`);
  if (process.env.SWITCH_OUT) writeFileSync(process.env.SWITCH_OUT, JSON.stringify({ summary, rows }, null, 1));
  expect(exercised === ready.length && exercised >= 2, `exercised ${exercised} of ${ready.length} ready languages`).toBe(true);
  expect(writes, 'a language switch sent a write to the plan API (generation, refresh or edit)').toEqual([]);
});
