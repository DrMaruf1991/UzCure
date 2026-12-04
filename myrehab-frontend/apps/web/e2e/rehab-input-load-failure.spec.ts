import { expect, test, type Page } from '@playwright/test';

/**
 * A screen that failed to LOAD must not report a submission that never happened.
 *
 * doctor-plans-gate.tsx set LoadState 'error' from the initial roster+jobs
 * fetch and rendered `copy.failed` for it — "The plan could not be requested.
 * Nothing was saved." That sentence is the SUBMIT failure: it is a statement
 * about durable server state, correct only after a request the server refused.
 * A GET that failed makes no such request, so the screen was asserting the
 * outcome of a POST the browser had never sent. The retry button beside it was
 * the English literal "Try again" in all four languages, and it called
 * location.reload(), which throws away every character the doctor had typed.
 *
 * Four things are asserted here, each of which fails on the pre-fix component:
 *   1. a roster failure never renders the submission sentence;
 *   2. it names what actually failed, in the doctor's language;
 *   3. its retry re-runs the fetch inside the live page rather than reloading,
 *      proven by a window flag that a reload would destroy;
 *   4. a jobs failure degrades to a named unavailable panel instead of taking
 *      the whole screen down, because the roster it needs did load.
 */
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

/**
 * Match by PATH, not by origin.
 *
 * This read `process.env.NEXT_PUBLIC_API_BASE_URL` — which the Playwright
 * process does not have, because `.env.local` is loaded by the dev server and
 * not by the test runner. So it defaulted to the production origin, every
 * `page.route` bound to a host the browser never called, and all four mocks
 * were inert: the page made real unauthenticated requests to the local backend
 * and rendered "Sign in to continue". The assertions below were not failing —
 * they were never reached.
 *
 * A glob over the path works whatever origin the build points at, which is the
 * property a contract test about failure states actually needs.
 */
const API_GLOB = '**/api/**';

const SESSION = {
  role: 'doctor',
  user_id: 1,
  display_name: 'Dr Preview',
  current_clinic_slug: 'qa',
  workspace_read_only: false
};

const ROSTER = [
  { patient_id: 42, name: 'Dilshod Karimov', diagnosis: 'Post-stroke gait rehabilitation' }
];

/**
 * Which of the two initial GETs is currently failing, plus how many times each
 * has been called.
 *
 * A FLAG rather than a scripted sequence: React runs an effect twice in
 * development, so "fail the first call, succeed the second" recovers on its own
 * before the test has clicked anything, and the test then passes for a reason
 * that has nothing to do with the retry.
 */
type Stack = {
  rosterFails: boolean;
  jobsFails: boolean;
  roster: number;
  jobs: number;
  /** Milliseconds the plan-history GET is held open. */
  jobsDelayMs?: number;
  /** What POST /plans/jobs answers. Absent means the route is never posted to. */
  submitStatus?: number;
};

async function mockIntake(page: Page, stack: Stack) {
  await page.route(API_GLOB, async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace(/^\/api/, '');
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

    if (path === '/auth/session-context') return json(SESSION);
    // The workspace shell asks for these before the composer mounts; a 404
    // here signs the session out and the screen under test never renders.
    if (path === '/auth/me') return json({ id: 1, role: 'doctor', full_name: 'Dr Preview' });
    if (path.startsWith('/triage/') || path.startsWith('/doctor/')) return json([]);
    if (path === '/doctor-patient/my') {
      stack.roster += 1;
      return stack.rosterFails ? json({ detail: 'upstream unavailable' }, 503) : json(ROSTER);
    }
    if (path === '/doctor-patient/patient/42/chart')
      return json({
        patient_id: 42,
        medications: [],
        active_medication_count: 0,
        recent_symptoms: [],
        last_symptom: null,
        alerts: [],
        alert_count: 0,
        mdt_owner: null,
        recent_task_executions: []
      });
    if (path === '/plans/jobs' && route.request().method() === 'POST') {
      const status = stack.submitStatus ?? 202;
      return status === 202
        ? json({ job_id: 'acceptedjob00001', status: 'queued' }, 202)
        : json({ detail: 'refused' }, status);
    }
    if (path === '/plans/jobs') {
      stack.jobs += 1;
      if (stack.jobsDelayMs) await new Promise((resolve) => setTimeout(resolve, stack.jobsDelayMs));
      return stack.jobsFails
        ? json({ detail: 'upstream unavailable' }, 500)
        : json({ items: [] });
    }
    return route.fulfill({ status: 404, body: '{}' });
  });
}

// At least 20 words: the case history is 20 to 900 words (a2d0b065).
const CASE = 'Post-stroke patient with gait instability, mild right-sided weakness and fatigue on stairs; walks 20 m with a frame, one near-fall last week, goal: climb the home stairs safely.';

async function writeACase(page: Page) {
  await page.getByRole('combobox', { name: 'Search by patient name or ID' }).fill('42');
  await page.getByRole('textbox', { name: 'Case history', exact: true }).fill(CASE);
  await expect(page.getByRole('button', { name: 'Generate rehabilitation plan' })).toBeEnabled();
  await page.getByRole('button', { name: 'Generate rehabilitation plan' }).click();
}

test('a failed roster load never claims a plan request failed', async ({ page }) => {
  await mockIntake(page, { rosterFails: true, jobsFails: false, roster: 0, jobs: 0 });
  await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });

  await expect(page.getByRole('heading', { name: 'Your patient list did not load' })).toBeVisible();
  // The exact sentence that belongs to a refused submission. The browser made
  // no POST here, so it may not appear anywhere on this screen.
  await expect(page.getByText('Nothing was saved.')).toHaveCount(0);
  await expect(page.getByText('The plan could not be requested.')).toHaveCount(0);
  await expect(
    page.getByText(
      'This screen could not reach your patient list, so there is nobody to generate for. Nothing was submitted and no generation was started.'
    )
  ).toBeVisible();
});

test('retry re-fetches inside the live page instead of reloading it', async ({ page }) => {
  const stack: Stack = { rosterFails: true, jobsFails: false, roster: 0, jobs: 0 };
  await mockIntake(page, stack);
  await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Your patient list did not load' })).toBeVisible();
  const before = stack.roster;
  stack.rosterFails = false;

  // A value that only survives if the document is never re-created. This is the
  // machine-checkable difference between re-running the fetch and calling
  // location.reload(), which discards the case history the doctor has typed.
  await page.evaluate(() => {
    (window as unknown as { __intakeSurvived?: boolean }).__intakeSurvived = true;
  });

  await page.getByRole('button', { name: 'Load the patient list again' }).click();

  await expect(page.getByRole('heading', { name: 'Create a rehabilitation plan' })).toBeVisible();
  expect(
    await page.evaluate(
      () => (window as unknown as { __intakeSurvived?: boolean }).__intakeSurvived === true
    )
  ).toBe(true);
  expect(stack.roster).toBeGreaterThan(before);
});

test('the retry control is translated, not an English literal', async ({ page }) => {
  await page.addInitScript(() => {
    try {
      localStorage.setItem('myrehab_lang', 'ru');
    } catch {
      /* storage unavailable — the test still drives the default language */
    }
  });
  await mockIntake(page, { rosterFails: true, jobsFails: false, roster: 0, jobs: 0 });
  await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });

  await expect(
    page.getByRole('heading', { name: 'Список пациентов не загрузился' })
  ).toBeVisible();
  await expect(
    page.getByRole('button', { name: 'Загрузить список пациентов заново' })
  ).toBeVisible();
  await expect(page.getByRole('button', { name: 'Try again' })).toHaveCount(0);
});

test('a failed plan-history load degrades instead of taking the screen down', async ({ page }) => {
  const stack: Stack = { rosterFails: false, jobsFails: true, roster: 0, jobs: 0 };
  await mockIntake(page, stack);
  await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });

  // The roster loaded, so the doctor can still choose a patient and generate.
  await expect(page.getByRole('heading', { name: 'Create a rehabilitation plan' })).toBeVisible();
  await expect(page.getByText('Nothing was saved.')).toHaveCount(0);
  await page.getByRole('combobox', { name: 'Search by patient name or ID' }).fill('42');

  await expect(
    page.getByText('Previous plans for this patient could not be loaded. Everything else on this screen is unaffected.')
  ).toBeVisible();
  const before = stack.jobs;
  stack.jobsFails = false;
  await page.getByRole('button', { name: 'Load previous plans again' }).click();
  await expect(page.getByText('No plans yet for this patient.')).toBeVisible();
  expect(stack.jobs).toBeGreaterThan(before);
});

/**
 * THE OTHER HALF OF THE SAME CONTRACT.
 *
 * Everything above asserts the sentence is ABSENT where it does not belong.
 * Nothing asserted it still appears where it does, which is the case it exists
 * for — and a change that stopped showing it on a real 422 would have passed
 * every test in this suite. `grep -rn 'Nothing was saved' e2e/*.spec.ts` found
 * no test that expected the string.
 *
 * doctor-plans-gate.tsx:766-771 draws the line at `refused = response.status <
 * 500`, and the line is load-bearing: every 4xx this route raises is raised
 * BEFORE job_repo.create, so a sub-500 answer really does mean no job exists,
 * while a 5xx, an abort or a dropped connection means a plan may be generating
 * right now under the idempotency key the browser sent.
 */
test('a genuinely refused submission does say "Nothing was saved."', async ({ page }) => {
  await mockIntake(page, {
    rosterFails: false,
    jobsFails: false,
    roster: 0,
    jobs: 0,
    submitStatus: 422
  });
  await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });
  await writeACase(page);

  await expect(
    page.getByText('The plan could not be requested. Nothing was saved.')
  ).toBeVisible();
  // A refusal is knowable, so the "we do not know" state must not also appear.
  await expect(page.getByText('We stopped waiting for a reply.', { exact: false })).toHaveCount(0);
  await expect(page.getByRole('link', { name: 'Open review queue' })).toHaveCount(0);
});

test('a server error does not claim nothing was saved', async ({ page }) => {
  await mockIntake(page, {
    rosterFails: false,
    jobsFails: false,
    roster: 0,
    jobs: 0,
    submitStatus: 503
  });
  await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });
  await writeACase(page);

  await expect(page.getByText('Nothing was saved.')).toHaveCount(0);
  await expect(
    page.getByText('We stopped waiting for a reply.', { exact: false })
  ).toBeVisible();
  // The one move that resolves "we do not know" is looking at the queue.
  await expect(page.getByRole('link', { name: 'Open review queue' })).toBeVisible();
});

/**
 * "No plans yet for this patient." IS A CLINICAL NEGATIVE.
 *
 * The roster and the plan history used to share one Promise.all, so the screen
 * stayed in its loading state until both settled and this card never rendered
 * mid-flight. Split, `state` reaches 'ready' on the roster alone while
 * the patient's /plans/jobs — the heavier of the two — is still out, and a card
 * modelling two states where there are now three fell through to the negative.
 * On a deep link from the patient chart the patient is bound at mount, so the
 * card is on screen for that whole window: a doctor can read a definite "no
 * plans", miss a prior job sitting in needs_clinician_input, and generate a
 * duplicate.
 */
test('the previous-plans card never says "no plans" before it has read them', async ({ page }) => {
  await mockIntake(page, {
    rosterFails: false,
    jobsFails: false,
    roster: 0,
    jobs: 0,
    jobsDelayMs: 2500
  });
  await page.goto(`${basePath}/dashboard/composer?patient_id=42`, {
    waitUntil: 'domcontentloaded'
  });

  await expect(page.getByRole('heading', { name: 'Previous plans for this patient' })).toBeVisible();
  await expect(page.getByText('Reading this patient’s previous plans…')).toBeVisible();
  await expect(page.getByText('No plans yet for this patient.')).toHaveCount(0);

  // And once it HAS read them, an empty answer is stated as empty.
  await expect(page.getByText('No plans yet for this patient.')).toBeVisible({ timeout: 10000 });
  await expect(page.getByText('Reading this patient’s previous plans…')).toHaveCount(0);
});
