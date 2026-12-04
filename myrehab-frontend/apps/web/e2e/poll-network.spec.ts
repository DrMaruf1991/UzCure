/* The job read belongs to one owner, is paced by the server, and is honest
 * about failure (A-POLL-2; review-frontend §3). Every read is counted at
 * page.route; the page's own fetch calls are recorded by an init script to
 * read their cache mode. */
import { expect, test, type Page, type Route } from '@playwright/test';

import { PATIENT_ID, jobRecord, serveJobRecord, type ExtraRoute, type JobRecordName } from './fixtures/job-records';
import type { JobRecord } from '../src/lib/job-contract';
import { expectProgression, localeBundle, rowStates } from './support/progression';

const en = localeBundle('en');

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
type Read = { at: number; status: number };
type Answer = { status: number; headers?: Record<string, string>; body?: unknown } | null;

async function watch(page: Page, name: JobRecordName, overrides: Partial<JobRecord> = {}, answer?: (n: number) => Answer, extra?: ExtraRoute) {
  const job = jobRecord(name, overrides);
  const reads: Read[] = [];
  await serveJobRecord(page, job, async (route: Route, path: string, method: string) => {
    if (path === `/plans/jobs/${job.job_id}` && method === 'GET') {
      const custom = answer?.(reads.length) ?? null;
      const status = custom?.status ?? 200;
      reads.push({ at: Date.now(), status });
      await route.fulfill({
        status,
        contentType: 'application/json',
        headers: { 'Access-Control-Expose-Headers': 'Retry-After, Date', ...(custom?.headers ?? {}) },
        body: JSON.stringify(custom?.body ?? job),
      });
      return true;
    }
    return extra ? extra(route, path, method) : false;
  });
  await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`, { waitUntil: 'domcontentloaded' });
  await page.locator('[data-screen="progress"]').waitFor({ state: 'visible', timeout: 60_000 });
  return { job, reads };
}

const setHidden = (page: Page, hidden: boolean) =>
  page.evaluate((value) => {
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => value });
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => (value ? 'hidden' : 'visible') });
    document.dispatchEvent(new Event('visibilitychange'));
  }, hidden);

test('the screen that loaded the job is the only reader at mount', async ({ page }) => {
  const { reads } = await watch(page, 'author-running', { poll_after_ms: 5000 });
  await page.waitForTimeout(1500);
  expect(reads.length).toBe(1);
});

test('the next read waits the server poll_after_ms', async ({ page }) => {
  const { reads } = await watch(page, 'author-running', { poll_after_ms: 600 });
  await expect.poll(() => reads.length, { timeout: 10_000 }).toBeGreaterThanOrEqual(5);
  const gaps = reads.slice(1).map((read, i) => read.at - reads[i].at);
  for (const gap of gaps.slice(1)) {
    expect(gap).toBeGreaterThanOrEqual(550);
    expect(gap).toBeLessThan(1500);
  }
});

test('a 429 with Retry-After is not asked again before it says', async ({ page }) => {
  const { reads } = await watch(page, 'author-running', { poll_after_ms: 500 }, (n) =>
    n === 1 ? { status: 429, headers: { 'Retry-After': '3' }, body: { success: false, error: { code: 'RATE_LIMITED', message: 'Rate limit exceeded.' } } } : null);
  await expect.poll(() => reads.length, { timeout: 10_000 }).toBeGreaterThanOrEqual(3);
  expect(reads[1].status).toBe(429);
  expect(reads[2].at - reads[1].at).toBeGreaterThanOrEqual(2900);
});

test('two server errors back off two seconds, then four', async ({ page }) => {
  const { reads } = await watch(page, 'author-running', { poll_after_ms: 500 }, (n) =>
    n === 1 || n === 2 ? { status: 503, body: { success: false, error: { code: 'SERVICE_UNAVAILABLE', message: 'unavailable' } } } : null);
  await expect.poll(() => reads.length, { timeout: 15_000 }).toBeGreaterThanOrEqual(4);
  expect(reads[2].at - reads[1].at).toBeGreaterThanOrEqual(1900);
  expect(reads[3].at - reads[2].at).toBeGreaterThanOrEqual(3900);
});

test('a JSON-only throttle delay survives a visibility wake', async ({ page }) => {
  const { reads } = await watch(page, 'author-running', { poll_after_ms: 500 }, n =>
    n === 1 ? { status: 429, body: { success: false, retry_after_seconds: 3 } } : null);
  await expect.poll(() => reads.length).toBe(2);
  await page.waitForTimeout(150);
  await setHidden(page, true);
  await setHidden(page, false);
  await expect.poll(() => reads.length, {timeout:10000}).toBeGreaterThanOrEqual(3);
  expect(reads[2].at - reads[1].at).toBeGreaterThanOrEqual(2900);
});

test('the initial job read honors JSON-only throttle delay', async ({ page }) => {
  const { reads } = await watch(page, 'author-running', { poll_after_ms: 5000 }, n =>
    n === 0 ? { status: 429, body: { success: false, retry_after_seconds: 3 } } : null);
  expect(reads[0].status).toBe(429);
  await expect.poll(() => reads.length, { timeout: 10_000 }).toBeGreaterThanOrEqual(2);
  expect(reads[1].at - reads[0].at).toBeGreaterThanOrEqual(2900);
});

test('a hidden tab asks nothing; returning to it asks at once', async ({ page }) => {
  const { reads } = await watch(page, 'author-running', { poll_after_ms: 500 });
  await expect.poll(() => reads.length).toBeGreaterThanOrEqual(2);
  await setHidden(page, true);
  await page.waitForTimeout(700); // a read already in flight may still land
  const before = reads.length;
  await page.waitForTimeout(3000);
  expect(reads.length, 'no read while hidden').toBe(before);
  const shown = Date.now();
  await setHidden(page, false);
  await expect.poll(() => reads.length).toBe(before + 1);
  expect(reads[before].at - shown).toBeLessThan(500);
});

test('the network coming back asks at once after a failure without a server delay', async ({ page }) => {
  const { reads } = await watch(page, 'author-running', { poll_after_ms: 500 }, (n) =>
    n === 1 ? { status: 503, body: {} } : null);
  await expect.poll(() => reads.length).toBe(2);
  const back = Date.now();
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await expect.poll(() => reads.length, { timeout: 2000 }).toBe(3);
  expect(reads[2].at - back).toBeLessThan(500);
});

test('leaving the screen aborts the read in flight', async ({ page }) => {
  const job = jobRecord('author-running', { poll_after_ms: 300 });
  let served = 0;
  await serveJobRecord(page, job, async (route, path, method) => {
    if (path !== `/plans/jobs/${job.job_id}` || method !== 'GET') return false;
    served += 1;
    if (served === 1) await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(job) });
    return true; // the second read is never answered
  });
  const aborted: string[] = [];
  page.on('requestfailed', (request) => {
    if (request.url().includes(`/plans/jobs/${job.job_id}`)) aborted.push(request.failure()?.errorText ?? '');
  });
  await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`);
  await page.locator('[data-screen="progress"]').waitFor({ state: 'visible', timeout: 60_000 });
  await expect.poll(() => served).toBe(2);
  await page.getByRole('link', { name: 'Return to review queue' }).click();
  await expect(page).toHaveURL(/\/dashboard\/inbox/);
  await expect.poll(() => aborted.length).toBe(1);
});

test('a record naming another job is refused and never painted', async ({ page }) => {
  const other = jobRecord('verify-running', { job_id: 'jrsomeoneelse01' });
  const { reads } = await watch(page, 'author-running', { poll_after_ms: 400 }, (n) => (n === 1 ? { status: 200, body: other } : null));
  const stage = page.locator('[data-screen="progress"]');
  await expect(stage.locator('[data-progression-refused="identity"]')).toBeVisible();
  await expect(stage.locator('[data-progression-phase="verifying"]')).not.toHaveAttribute('data-state', 'active');
  const settled = reads.length;
  await page.waitForTimeout(1500);
  expect(reads.length).toBe(settled);
});

test('an expired access token is refreshed once and the run stays watched', async ({ page }) => {
  let refreshes = 0;
  const { reads } = await watch(page, 'author-running', { poll_after_ms: 400 },
    (n) => (n === 1 ? { status: 401, body: { detail: 'Could not validate credentials' } } : null),
    async (route, path) => {
      if (path !== '/auth/refresh') return false;
      refreshes += 1;
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ token_type: 'bearer', csrf_token: 'fresh-token' }) });
      return true;
    });
  await expect.poll(() => reads.length, { timeout: 10_000 }).toBeGreaterThanOrEqual(4);
  expect(refreshes).toBe(1);
  expect(reads[2].status).toBe(200);
  expect(reads[2].at - reads[1].at, 'the refused read is retried at once').toBeLessThan(1000);
  await expect(page.locator('[data-screen="progress"]')).toHaveAttribute('data-progression-state', 'live');
  await expect(page.getByText('Sign in to continue.')).toHaveCount(0);
});

test('a refused refresh ends the session once and stops asking', async ({ page }) => {
  let refreshes = 0;
  const { reads } = await watch(page, 'author-running', { poll_after_ms: 400 },
    (n) => (n >= 1 ? { status: 401, body: { detail: 'Could not validate credentials' } } : null),
    async (route, path) => {
      if (path !== '/auth/refresh') return false;
      refreshes += 1;
      await route.fulfill({ status: 401, contentType: 'application/json', body: JSON.stringify({ detail: 'Session expired' }) });
      return true;
    });
  /* The session ended while the workspace was in use, so the sign-in card
     says it EXPIRED (states.tsx SignedOutState, session.tsx SESSION_ENDED_KEY),
     not the first-visit "Sign in to continue". */
  const signedOut = page.locator('[data-session-ended="true"]');
  await expect(signedOut).toBeVisible();
  await expect(signedOut).toContainText(en['sharedStateSessionExpiredTitle']);
  /* It passed with no refresh at all while the session fixture lacked
     csrf_token; it has to prove the refused refresh, not just the sign-out. */
  expect(refreshes, 'the refresh was actually attempted, once').toBe(1);
  const settled = reads.length;
  await page.waitForTimeout(1500);
  expect(reads.length).toBe(settled);
});

test('a retryable technical failure continues on the same job, keeping its finished phases (C5)', async ({ page }) => {
  const failed = jobRecord('failed-technical-retryable');
  // Only the failed layer is re-dispatched; understanding stays done.
  const resumed = jobRecord('author-running', { job_id: failed.job_id, poll_after_ms: 400 });
  let retried = 0;
  const { reads } = await watch(page, 'failed-technical-retryable', {},
    (n) => (retried && n >= 1 ? { status: 200, body: resumed } : null),
    async (route, path, method) => {
      if (path !== `/plans/jobs/${failed.job_id}/retry` || method !== 'POST') return false;
      retried += 1;
      await route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ job_id: failed.job_id, status: 'queued' }) });
      return true;
    });
  const stage = page.locator('[data-screen="progress"]');
  await expect(stage).toHaveAttribute('data-progression-state', 'technical_failure');
  await stage.getByRole('button', { name: 'Retry this generation' }).click();
  await expect.poll(() => retried).toBe(1);
  await expect(stage).toHaveAttribute('data-progression-state', 'live');
  // The same job continues: understanding stays done, constructing runs again.
  await expectProgression(page, rowStates, 'done,current,todo');
  await expect(page).toHaveURL(new RegExp(`job_id=${failed.job_id}$`));
  expect(reads.length).toBeGreaterThanOrEqual(2);
});

/* The retry route refuses by code (backend routes.py retry_plan_job); each
 * refusal says why in the doctor's language, not "did not restart" (M8). */
for (const [status, code] of [
  [409, 'RETRY_LIMIT_REACHED'],
  [409, 'JOB_SUPERSEDED'],
  [409, 'JOB_NOT_RETRYABLE'],
  [409, 'PATIENT_GENERATION_IN_PROGRESS'],
  [503, 'CLINICAL_POLICY_NOT_APPROVED'],
] as const) {
  const said = en[`refusal.${code}`];
  test(`a retry refused with ${code} says why (C5)`, async ({ page }) => {
    const failed = jobRecord('failed-technical-retryable');
    await watch(page, 'failed-technical-retryable', {}, undefined, async (route, path, method) => {
      if (path !== `/plans/jobs/${failed.job_id}/retry` || method !== 'POST') return false;
      await route.fulfill({ status, contentType: 'application/json', body: JSON.stringify({ success: false, error: { code, message: 'server words' } }) });
      return true;
    });
    const stage = page.locator('[data-screen="progress"]');
    await stage.getByRole('button', { name: en['prog.action.retry'] }).click();
    await expect(stage.getByText(said)).toBeVisible();
    await expect(stage.getByText('server words')).toHaveCount(0);
    await expect(stage.getByText(/did not restart this generation/)).toHaveCount(0);
  });
}

test('the job read lets the browser revalidate instead of forcing no-store', async ({ page }) => {
  await page.addInitScript(() => {
    const modes: string[] = [];
    (window as unknown as { __jobCacheModes: string[] }).__jobCacheModes = modes;
    const original = window.fetch.bind(window);
    window.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (/\/plans\/jobs\/[^/?]+$/.test(url) && (!init?.method || init.method === 'GET')) modes.push(String(init?.cache ?? 'default'));
      return original(input, init);
    };
  });
  const { reads } = await watch(page, 'author-running', { poll_after_ms: 400 });
  await expect.poll(() => reads.length).toBeGreaterThanOrEqual(3);
  const modes = await page.evaluate(() => (window as unknown as { __jobCacheModes: string[] }).__jobCacheModes);
  expect(modes.length).toBeGreaterThanOrEqual(3);
  expect(modes[0], 'the review gate first reads the initial job snapshot').toBe('default');
  expect(modes[1], 'the poller establishes its own fresh server clock anchor').toBe('reload');
  expect(modes.slice(2).filter((mode) => mode !== 'default')).toEqual([]);
  expect(modes).not.toContain('no-store');
});

const CASE = 'Synthetic case: 64-year-old, subacute ischaemic stroke four weeks ago, right-sided weakness, walks 20 m with a frame and one assistant, goal: climb the stairs at home independently.';

test('a lost Generate reply is recovered from the receipt of the same intent', async ({ page }) => {
  const job = jobRecord('queued');
  const posts: string[] = [];
  const receipts: string[] = [];
  await serveJobRecord(page, job, async (route, path, method) => {
    if (path === '/plans/jobs' && method === 'POST') {
      posts.push(route.request().headers()['idempotency-key']);
      await route.abort('failed');
      return true;
    }
    if (path === `/plans/job-receipts/${PATIENT_ID}`) {
      receipts.push(route.request().headers()['idempotency-key']);
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ job_id: job.job_id, status: 'queued', replayed: true }) });
      return true;
    }
    return false;
  });
  await page.goto(`${basePath}/dashboard/composer?patient_id=${PATIENT_ID}`);
  await page.locator('#composer-history').fill(CASE);
  await page.locator('button[type=submit][form="composer-form"]').click();
  await expect(page).toHaveURL(new RegExp(`job_id=${job.job_id}`));
  expect(receipts).toEqual(posts);
});

/* UA-1: admission committed the job AFTER the browser stopped waiting, so the
 * first receipt read misses it. The composer says it does not know yet, keeps
 * reading the same intent's receipt, and opens the job when it appears. */
test('a Generate whose job commits after the reply was lost is opened when its receipt appears', async ({ page }) => {
  const job = jobRecord('queued');
  const receipts: string[] = [];
  await serveJobRecord(page, job, async (route, path, method) => {
    if (path === '/plans/jobs' && method === 'POST') {
      await route.abort('failed');
      return true;
    }
    if (path === `/plans/job-receipts/${PATIENT_ID}`) {
      receipts.push(route.request().headers()['idempotency-key']);
      if (receipts.length === 1) await route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ detail: 'not yet' }) });
      else await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ job_id: job.job_id, status: 'queued', replayed: true }) });
      return true;
    }
    return false;
  });
  await page.goto(`${basePath}/dashboard/composer?patient_id=${PATIENT_ID}`);
  await page.locator('#composer-history').fill(CASE);
  await page.locator('button[type=submit][form="composer-form"]').click();
  await expect(page.getByText(/We stopped waiting for a reply/)).toBeVisible();
  await expect(page).toHaveURL(new RegExp(`job_id=${job.job_id}`), { timeout: 15_000 });
  expect(receipts.length).toBe(2);
  expect(new Set(receipts).size).toBe(1);
});

/* The policy gate refuses BEFORE a job exists (backend routes.py
 * prepare_payload, 503 CLINICAL_POLICY_NOT_APPROVED), so this 5xx is a known
 * refusal, not an unconfirmed reply (M8). */
test('a Generate refused because the clinical policy is not loaded says so, not that the reply was lost', async ({ page }) => {
  const receipts: string[] = [];
  await serveJobRecord(page, jobRecord('queued'), async (route, path, method) => {
    if (path === '/plans/jobs' && method === 'POST') {
      await route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ success: false, error: { code: 'CLINICAL_POLICY_NOT_APPROVED', message: 'Clinical policy approval is required before generation' } }) });
      return true;
    }
    if (path.startsWith('/plans/job-receipts/')) receipts.push(path);
    return false;
  });
  await page.goto(`${basePath}/dashboard/composer?patient_id=${PATIENT_ID}`);
  await page.locator('#composer-history').fill(CASE);
  await page.locator('button[type=submit][form="composer-form"]').click();
  // The refusal's own reason, in the doctor's words, after the nothing-was-saved line.
  const message = page.locator('#composer-message');
  await expect(message).toContainText(en['refusal.CLINICAL_POLICY_NOT_APPROVED']);
  await expect(message).not.toContainText('Clinical policy approval is required before generation');
  await expect(page.getByText(/We stopped waiting for a reply/)).toHaveCount(0);
  expect(receipts).toEqual([]);
});

test('another clinician\'s generation is refused as theirs, and never sent to Patient 360 to follow (C6)', async ({ page }) => {
  await serveJobRecord(page, jobRecord('queued'), async (route, path, method) => {
    if (path !== '/plans/jobs' || method !== 'POST') return false;
    await route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ success: false, error: { code: 'PATIENT_GENERATION_IN_PROGRESS', message: 'A plan is already being generated for this patient.' } }) });
    return true;
  });
  await page.goto(`${basePath}/dashboard/composer?patient_id=${PATIENT_ID}`);
  await page.locator('#composer-history').fill(CASE);
  await page.locator('button[type=submit][form="composer-form"]').click();
  await expect(page.locator('#composer-message')).toContainText('A run another clinician started does not appear in your Patient 360');
  await expect(page.locator('#composer-message')).not.toContainText('Follow it from Patient 360');
});

/* C6: `joined: true` answers a CHANGED request with the patient's running job.
 * The job was generated from the earlier text, so adopting it would drop the
 * revision without a word (final review I1). The composer stays, keeps the
 * text, and says so; the running job is one link away. */
const JOINED = /A generation for this patient from your earlier text is still running\. Your changes were not used\./;

test('a Generate that joined the patient\'s running job keeps the case and says the changes were not used (C6)', async ({ page }) => {
  const running = jobRecord('author-running');
  await serveJobRecord(page, running, async (route, path, method) => {
    if (path !== '/plans/jobs' || method !== 'POST') return false;
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ job_id: running.job_id, status: 'running', replayed: false, joined: true }) });
    return true;
  });
  await page.goto(`${basePath}/dashboard/composer?patient_id=${PATIENT_ID}`);
  await page.locator('#composer-history').fill(CASE);
  await page.locator('button[type=submit][form="composer-form"]').click();
  const alert = page.getByRole('alert').filter({ hasText: JOINED });
  await expect(alert).toBeVisible();
  await expect(page).toHaveURL(new RegExp(`patient_id=${PATIENT_ID}`));
  await expect(page).not.toHaveURL(/job_id=/);
  await expect(page.locator('#composer-history')).toHaveValue(CASE);
  await alert.getByRole('link', { name: 'Open it' }).click();
  await expect(page).toHaveURL(new RegExp(`job_id=${running.job_id}`));
});

test('a revised case that joins the running job survives, in the composer and after a reload (C6)', async ({ page }) => {
  const running = jobRecord('author-running');
  // The earlier Generate is on record: the composer opens on "Case submitted".
  await page.addInitScript(({ patientId, jobId }) => {
    if (sessionStorage.getItem('seeded')) return;
    sessionStorage.setItem('seeded', '1');
    sessionStorage.setItem('uzcure.intakeDraft', JSON.stringify({
      patientId, scope: '1:qa', history: 'Synthetic case: 64-year-old, subacute stroke, walks 20 m with a frame.', gender: '', language: '',
      submittedJobId: jobId, submittedScope: '1:qa',
    }));
  }, { patientId: PATIENT_ID, jobId: running.job_id });
  const receipts: string[] = [];
  await serveJobRecord(page, running, async (route, path, method) => {
    // The reply is lost; the receipt of the same intent says it joined.
    if (path === '/plans/jobs' && method === 'POST') {
      await route.abort('failed');
      return true;
    }
    if (path === `/plans/job-receipts/${PATIENT_ID}`) {
      receipts.push(route.request().headers()['idempotency-key']);
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ job_id: running.job_id, status: 'running', replayed: false, joined: true }) });
      return true;
    }
    return false;
  });
  await page.goto(`${basePath}/dashboard/composer?patient_id=${PATIENT_ID}`);
  await page.getByRole('button', { name: 'Revise as a new case' }).click();
  const revised = `${CASE} New since the last run: started apixaban 5 mg twice daily.`;
  await page.locator('#composer-history').fill(revised);
  await page.locator('button[type=submit][form="composer-form"]').click();
  await expect(page.getByRole('alert').filter({ hasText: JOINED })).toBeVisible();
  expect(receipts).toHaveLength(1);
  await expect(page.locator('#composer-history')).toHaveValue(revised);
  await expect(page.locator('#composer-history')).toBeEnabled();
  // The draft was not rewritten as the earlier job's submitted case.
  await page.reload();
  await expect(page.locator('#composer-history')).toHaveValue(revised);
  await expect(page.getByText('Case submitted')).toHaveCount(0);
  await expect(page.locator('button[type=submit][form="composer-form"]')).toBeEnabled();
});

/* The alert sends the doctor to the running job. When that earlier job
 * reaches a plan, the plan screen releases the draft it produced, and only
 * that one: the unsent revision is not its case (re-review of I1). */
test('a revised case survives following the joined job to its plan and coming back to the case (C6)', async ({ page }) => {
  const running = jobRecord('author-running', { poll_after_ms: 300 });
  await serveJobRecord(page, running, async (route, path, method) => {
    if (path !== '/plans/jobs' || method !== 'POST') return false;
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ job_id: running.job_id, status: 'running', replayed: false, joined: true }) });
    return true;
  });
  await page.goto(`${basePath}/dashboard/composer?patient_id=${PATIENT_ID}`);
  const revised = `${CASE} New since the last run: started apixaban 5 mg twice daily.`;
  await page.locator('#composer-history').fill(revised);
  await page.locator('button[type=submit][form="composer-form"]').click();
  await page.getByRole('alert').filter({ hasText: JOINED }).getByRole('link', { name: 'Open it' }).click();
  await page.locator('[data-screen="progress"]').waitFor({ state: 'visible', timeout: 60_000 });
  // The earlier job produces its plan while the doctor watches it.
  Object.assign(running, jobRecord('succeeded', { job_id: running.job_id }));
  await page.locator('[data-screen="plan"]').waitFor({ state: 'visible', timeout: 30_000 });
  await page.goto(`${basePath}/dashboard/composer?patient_id=${PATIENT_ID}`);
  await expect(page.locator('#composer-history')).toHaveValue(revised);
  await expect(page.getByText('An unsent case history for this patient was restored in this tab.')).toBeVisible();
});

test('the plan screen still releases the case that produced its plan', async ({ page }) => {
  const job = jobRecord('succeeded');
  await page.addInitScript(({ patientId, jobId, history }) => {
    if (sessionStorage.getItem('seeded')) return;
    sessionStorage.setItem('seeded', '1');
    sessionStorage.setItem('uzcure.intakeDraft', JSON.stringify({
      patientId, scope: '1:qa', history, gender: '', language: '', submittedJobId: jobId, submittedScope: '1:qa',
    }));
  }, { patientId: PATIENT_ID, jobId: job.job_id, history: CASE });
  await serveJobRecord(page, job);
  await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`);
  await page.locator('[data-screen="plan"]').waitFor({ state: 'visible', timeout: 60_000 });
  await expect.poll(() => page.evaluate(() => sessionStorage.getItem('uzcure.intakeDraft'))).toBeNull();
});
