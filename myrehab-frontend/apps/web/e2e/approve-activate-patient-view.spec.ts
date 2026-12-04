/* Approval is one atomic call whose receipt the doctor sees, and its
 * consequence is visible where the doctor and the patient look next (C7,
 * A-FE-7). Fixture-driven; e2e/local-stack-rehab.spec.ts (P3-T10) runs the
 * same flow against the local stack. */
import { expect, test, type Page } from '@playwright/test';

import { PATIENT_ID, jobRecord, serveJobRecord } from './fixtures/job-records';
import { atomicExchange } from './fixtures/atomic-activation';
import { PLAN_JOB } from './fixtures/rehab-generation';
import { API_GLOB, apiPath } from './support/local-api';
import { readJobRecord, type JobRecord } from '../src/lib/job-contract';
import emptyPlan from '../contracts/plan-review/1.2.0/fixtures/jobs/empty_plan.json';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

/** Every question the server asks before approval: each finding decided, each media question answered.
 *  The test ids are the ones P4-T9's production Chrome run drives. */
async function answerOpenQuestions(page: Page) {
  for (const accept of await page.getByTestId('finding-disposition-accept').all()) await accept.check();
  const withoutVideo = page.getByRole('button', { name: 'Accept without video' });
  while (await withoutVideo.count()) await withoutVideo.first().click();
}

async function approve(page: Page) {
  await answerOpenQuestions(page);
  await page.locator('#plan-approve-form').getByRole('textbox', { name: 'Note (optional)', exact: true }).fill('Reviewed against the case; supervision arranged.');
  await page.getByTestId('approve-activate').click();
  await page.locator('[data-dialog-confirm]').click();
}

async function openPlan(page: Page, job: JobRecord) {
  await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`);
  await page.getByTestId('plan-workspace').waitFor({ state: 'visible', timeout: 90_000 });
}

test('the composer carries the hooks P4-T9 drives, and ?patient_id= preselects the patient', async ({ page }) => {
  await serveJobRecord(page, jobRecord('succeeded'));
  await page.goto(`${basePath}/dashboard/composer?patient_id=${PATIENT_ID}`);
  await expect(page.getByTestId('composer-generate')).toBeVisible({ timeout: 60_000 });
  await expect(page.locator('#composer-history')).toBeVisible();
  await expect(page.locator('#composer-language')).toBeVisible();
  await expect(page.locator('#composer-patient')).toHaveValue(/Dilshod Karimov/);
});

test('approving delivers in one call and shows the receipt, with the way to Patient 360', async ({ page }) => {
  const { succeededJob: job, approvedJob, activationReceipt } = atomicExchange();
  let currentJob = job;
  const posts: Array<{ path: string; body: Record<string, unknown> }> = [];
  await serveJobRecord(page, job, async (route, path, method) => {
    if (method === 'POST' && path.startsWith('/plans/')) posts.push({ path, body: route.request().postDataJSON() });
    if (path === `/plans/jobs/${job.job_id}/approve-activate` && method === 'POST') {
      currentJob = approvedJob;
      await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify(activationReceipt) });
      return true;
    }
    if (path === `/plans/jobs/${job.job_id}` && method === 'GET') {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(currentJob) });
      return true;
    }
    return false;
  });
  await openPlan(page, job);
  await approve(page);
  const shown = page.getByTestId('activation-receipt');
  await expect(shown).toContainText(`Plan #${activationReceipt.plan_id}`);
  await expect(shown).toHaveAttribute('data-plan-id', String(activationReceipt.plan_id));
  expect(posts.map((p) => p.path)).toEqual([`/plans/jobs/${job.job_id}/approve-activate`]);
  expect(posts[0].body).toMatchObject({ expected_patient_id: PATIENT_ID, expected_edit_count: 0, note: 'Reviewed against the case; supervision arranged.' });
  await expect(page.getByRole('button', { name: 'Deliver approved plan' })).toHaveCount(0);
  await expect(page.getByRole('link', { name: 'Open Patient 360' })).toHaveAttribute('href', `/dashboard/patient-chart?patient_id=${PATIENT_ID}`);
});

test('a lost approval reply is recovered from the activation receipt, not repeated', async ({ page }) => {
  const { succeededJob: job, approvedJob, replayReceipt } = atomicExchange();
  let currentJob = job;
  let approvals = 0;
  await serveJobRecord(page, job, async (route, path, method) => {
    if (path === `/plans/jobs/${job.job_id}/approve-activate` && method === 'POST') {
      approvals += 1;
      currentJob = approvedJob;
      await route.abort('failed');
      return true;
    }
    if (path === `/plans/jobs/${job.job_id}/activation`) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(replayReceipt) });
      return true;
    }
    if (path === `/plans/jobs/${job.job_id}` && method === 'GET') {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(currentJob) });
      return true;
    }
    return false;
  });
  await openPlan(page, job);
  await approve(page);
  await expect(page.getByTestId('activation-receipt')).toContainText(`Plan #${replayReceipt.plan_id}`);
  expect(approvals).toBe(1);
});

/* The transaction may still be committing when the reply is lost, so an
 * activation that is not there YET is not a failure (final review I3). */
test('a lost approval reply with nothing recovered yet says activation is unconfirmed, never that it failed', async ({ page }) => {
  const { succeededJob: job } = atomicExchange();
  const asked: string[] = [];
  await serveJobRecord(page, job, async (route, path, method) => {
    if (path === `/plans/jobs/${job.job_id}/approve-activate` && method === 'POST') {
      await route.abort('timedout');
      return true;
    }
    if (path === `/plans/jobs/${job.job_id}/activation`) {
      asked.push(path);
      await route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ detail: 'Activation not found' }) });
      return true;
    }
    if (path === '/plans/jobs' && method === 'GET' && new URL(route.request().url()).searchParams.get('status') === 'approved') {
      asked.push('approved list');
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0, limit: 100, has_next: false, next_cursor: null }) });
      return true;
    }
    return false;
  });
  await openPlan(page, job);
  await approve(page);
  await expect(page.getByText('Activation could not be confirmed. Reload the saved plan before trying again.')).toBeVisible();
  await expect(page.getByText('The action failed. No local or substitute state was created.')).toHaveCount(0);
  expect(asked).toEqual([`/plans/jobs/${job.job_id}/activation`, 'approved list']);
});

test('an approved job reopened shows its receipt, without scanning the job list or asking for the patient\'s delivery', async ({ page }) => {
  const { approvedJob: job, replayReceipt } = atomicExchange();
  const asked: string[] = [];
  await serveJobRecord(page, job, async (route, path) => {
    asked.push(path);
    if (path === `/plans/jobs/${job.job_id}/activation`) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(replayReceipt) });
      return true;
    }
    return false;
  });
  await openPlan(page, job);
  await expect(page.getByTestId('activation-receipt')).toContainText(`Plan #${replayReceipt.plan_id}`);
  expect(asked.filter((p) => p === '/plans/jobs')).toEqual([]);
  expect(asked.some((p) => /^\/plans\/\d+\/delivery$/.test(p))).toBe(false);
});

test('a plan with no exercises cannot be approved (production approved two, 2026-09-11)', async ({ page }) => {
  // The shared contract-fixture browser owner aliases only the route ID;
  // signed result, null patient binding, revision and server refusal stay whole.
  const job = readJobRecord({ ...emptyPlan, job_id: PLAN_JOB }, PLAN_JOB);
  expect(job, 'the whole server-produced empty-plan record parses').not.toBeNull();
  if (!job) throw new Error('Invalid empty-plan fixture');
  expect(job.review?.readiness.blockers.map(blocker => blocker.reason)).toContain('NO_EXERCISE');
  const activations: string[] = [];
  await serveJobRecord(page, job, async (_route, path, method) => {
    if (method === 'POST' && path.endsWith('/approve-activate')) activations.push(path);
    return false;
  });
  await openPlan(page, job);
  await expect(page.getByTestId('approve-activate')).toBeDisabled();
  await expect(page.locator('[data-exercise-row]')).toHaveCount(0);
  expect(activations).toEqual([]);
});

test('legacy jobs without server review remain readable but never offer approval', async ({ page }) => {
  const job = jobRecord('succeeded');
  let mutations = 0;
  await serveJobRecord(page, job, async (_route, _path, method) => {
    if (method === 'POST') mutations += 1;
    return false;
  });
  await openPlan(page, job);
  await expect(page.locator('#plan-decision')).toHaveAttribute('data-review-contract', 'missing');
  await expect(page.getByTestId('approve-activate')).toHaveCount(0);
  expect(mutations).toBe(0);
});

test('Patient 360 links each plan to its job and lists every generation with its state', async ({ page }) => {
  const job = jobRecord('approved');
  await serveJobRecord(page, job, async (route, path, method) => {
    const json = (body: unknown) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === `/plans/patient/${PATIENT_ID}`) {
      await json([{ plan_id: 91, diagnosis: 'Post-stroke left hemiparesis', status: 'delivered', created_at: '2026-09-12T10:10:01Z' }]);
      return true;
    }
    if (path === '/plans/jobs' && method === 'GET') {
      await json({ items: [
        { job_id: 'jrauthor0001', patient_id: PATIENT_ID, status: 'running', plan_id: null, created_at: '2026-09-12T11:00:00Z' },
        { job_id: job.job_id, patient_id: PATIENT_ID, status: 'approved', plan_id: 91, created_at: '2026-09-12T10:00:00Z' },
        { job_id: 'jrheld0001', patient_id: PATIENT_ID, status: 'needs_clinician_input', plan_id: null, created_at: '2026-09-11T09:00:00Z' },
      ], total: 3, limit: 24, has_next: false, next_cursor: null });
      return true;
    }
    return false;
  });
  await page.goto(`${basePath}/dashboard/patient-chart?patient_id=${PATIENT_ID}`);
  const plan = page.locator('#p360-plans tr[data-plan-id="91"]');
  await expect(plan.getByTestId('patient360-delivered')).toBeVisible();
  const link = plan.getByTestId('patient360-plan-link');
  await expect(link).toHaveAttribute('href', `/dashboard/composer?job_id=${job.job_id}`);
  await expect(link).toHaveAttribute('data-plan-id', '91');
  await expect(link).toHaveAttribute('data-job-id', job.job_id);
  const generations = page.locator('#p360-generations');
  await expect(generations.locator('tr[data-job-id="jrheld0001"]')).toContainText('Held for clinical review');
  await expect(generations.locator('tr[data-job-id="jrauthor0001"]')).toContainText('Generating');
  await expect(generations.locator('[data-job-id="jrauthor0001"]').getByRole('link', { name: 'Open & review' })).toHaveAttribute('href', '/dashboard/composer?job_id=jrauthor0001');
  // GET /plans/jobs is scoped to the doctor (backend job_repo), so the list says whose runs it holds (M2).
  await expect(generations).toContainText('Every plan generation you started for this patient');
});

test('an approval refused because the stored plan no longer matches its signature says so, by its code (M8)', async ({ page }) => {
  const { succeededJob: job } = atomicExchange();
  await serveJobRecord(page, job, async (route, path, method) => {
    if (path !== `/plans/jobs/${job.job_id}/approve-activate` || method !== 'POST') return false;
    await route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ code: 'SIGNED_ARTIFACT_MISMATCH', message: 'The stored generation artifact does not match its signature.' }) });
    return true;
  });
  await openPlan(page, job);
  await approve(page);
  /* The refusal's current wording (locales refusal.SIGNED_ARTIFACT_MISMATCH),
     read inside the decision block where it was caused. */
  await expect(page.locator('#plan-decision #plan-review-message')).toContainText('This saved plan no longer matches the version that was verified and cannot be approved.');
  await expect(page.getByText('The server refused this action.')).toHaveCount(0);
});

test('an approval refused because another revision was saved says the plan changed and to reload (v2 JOB_NOT_APPROVABLE)', async ({ page }) => {
  /* v2 refuses a stale expected_edit_count with the same 409
     JOB_NOT_APPROVABLE as every other precondition (approval_use_case.py:691),
     with an English message. The screen read the job again only on the edit
     path; on approve the doctor read "cannot be approved in its current state"
     and could not tell that a reload was the answer. */
  const { succeededJob: job } = atomicExchange();
  let reads = 0;
  await serveJobRecord(page, job, async (route, path, method) => {
    if (path === `/plans/jobs/${job.job_id}` && method === 'GET') reads += 1;
    if (path !== `/plans/jobs/${job.job_id}/approve-activate` || method !== 'POST') return false;
    Object.assign(job, { edit_count: 2 }); // another tab saved revision 2
    await route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ code: 'JOB_NOT_APPROVABLE', message: 'The plan was edited after you reviewed it (revision 2, you reviewed 0).' }) });
    return true;
  });
  await openPlan(page, job);
  const before = reads;
  await approve(page);
  await expect(page.locator('#plan-decision #plan-review-message')).toContainText('This plan was edited after you opened it, so it was not approved.');
  await expect(page.locator('#plan-decision #plan-review-message')).not.toContainText('cannot be approved in its current state');
  expect(reads, 'the job is read again to learn its revision').toBeGreaterThan(before);
});

test('the patient app shows the delivered plan', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await page.route(API_GLOB, async (route) => {
    const path = apiPath(route.request().url());
    const json = (body: unknown, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/auth/session-context') return json({ role: 'patient', user_id: 5, display_name: 'Dilshod Karimov', current_clinic_slug: 'qa', workspace_read_only: false });
    if (path === '/plans/my/current') {
      return json({ status: 'delivered', plan: { plan_id: 91, condition_name: 'Post-stroke left hemiparesis', status: 'delivered', current_phase_number: 1, total_phases: 1,
        phases: [{ phase_number: 1, phase_name: 'Standing balance and safe transfers', exercises: [{ name: 'Sit-to-stand from a raised chair', sets: 3, reps: 8 }] }] } });
    }
    return json({}, 404);
  });
  await page.goto(`${basePath}/dashboard/patient-plan`);
  const view = page.getByTestId('patient-plan');
  await expect(view).toHaveAttribute('data-plan-id', '91', { timeout: 60_000 });
  await expect(view.getByText('Post-stroke left hemiparesis').first()).toBeVisible();
});
