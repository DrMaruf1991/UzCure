/* The plan fields the screen used to drop, asserted where a doctor reads them.
 *
 * `check-plan-leaf-coverage.mjs` proves the negative — a field no component
 * mentions cannot be on screen — and it runs on every change because it needs
 * no browser. It cannot prove the positive: a component can name a field and
 * never paint it. This does, in all four delivered languages, against the real
 * review screen with the job response intercepted.
 *
 * The one that matters most clinically is `regression_criteria` (when to step
 * a patient back — the column existed all along and nothing ever wrote it).
 *
 * With explicit E2E doctor credentials this also exercises stack sign-in.
 * Otherwise this is a deterministic component contract with a mocked session;
 * it must never send default local credentials to the production API.
 */
import { expect, test, type Page } from '@playwright/test';
import { mockRehabApi } from './fixtures/rehab-generation';

import en from '../src/locales/en.json';
import ru from '../src/locales/ru.json';
import uz from '../src/locales/uz.json';
import uzCyrl from '../src/locales/uz-Cyrl.json';

const LOCALES: Record<string, Record<string, string>> = {
  en: en as Record<string, string>,
  ru: ru as Record<string, string>,
  uz: uz as Record<string, string>,
  'uz-Cyrl': uzCyrl as Record<string, string>,
};

const PHONE = process.env.E2E_DOCTOR_PHONE ?? '+998901234567';
const PASSWORD = process.env.E2E_DOCTOR_PASSWORD ?? 'LocalDoctor12345';
const LIVE_AUTH = Boolean(process.env.E2E_DOCTOR_PHONE && process.env.E2E_DOCTOR_PASSWORD);
test.beforeEach(async ({ page }) => {
  if (!LIVE_AUTH) await mockRehabApi(page);
});
const JOB_ID = 'aaaaaaaabbbbccccddddeeeeffff0000';

/* The values under test. Distinctive enough that finding them on the page
   cannot be a coincidental match against other plan prose. */
const REGRESSION = 'Effusion returns or pain above five for forty-eight hours';
const DAYS_PER_WEEK = 5;
/* Three more fields the doctor's screen dropped (Astra audit 2026-09-05):
   how to perform the movement, the pain ceiling the patient is told to stop
   at, and a patient-specific safety alert the safety check raised. */
const INSTRUCTIONS = 'Sit tall, straighten the knee slowly over three seconds and hold at the top';
const STOP_PAIN = 4;
const ALERT = 'Documented ibuprofen allergy';
const ALERT_DETAIL = 'Do not add an NSAID for post-session pain; use the prescribed paracetamol';

const RESULT = {
  plan_metadata: { title: 'Rehabilitation plan', total_weeks: 6 },
  verdict: 'proceed',
  decision: 'proceed',
  is_actionable: true,
  requires_doctor_review: true,
  output_language: 'en',
  phases: [
    {
      phase_number: 1,
      phase_name: 'Early loading',
      duration: 'Weeks 1-2',
      goal: 'Restore active extension',
      entry_criteria: 'Wound healed and no effusion',
      progression_criteria: 'Active extension within five degrees for three sessions',
      regression_criteria: REGRESSION,
      exercises: [
        {
          name: 'Seated knee extension',
          sets: 3,
          reps: 12,
          frequency: 'Most days',
          days_per_week: DAYS_PER_WEEK,
          instructions: INSTRUCTIONS,
          stop_if_pain_exceeds: STOP_PAIN,
          origin: 'registry',
          has_video: false,
          media_state: 'not_required',
          /* `Exercise.video_url` is typed `str = ""` (backend entities.py:364),
             so an empty string is the emptiest thing the API can send. `null`
             was a state the product cannot produce, and `mediaStateOf`
             (plan-workspace.tsx) branches on this field — so the media column
             was being reviewed against an input shape no doctor will ever
             meet. */
          video_url: '',
        },
      ],
    },
  ],
  safety_alerts: [{ alert: ALERT, detail: ALERT_DETAIL }],
};

const JOB = {
  id: JOB_ID,
  status: 'succeeded',
  progress_step: 'done',
  patient_id: 1,
  clinic_id: 1,
  output_language: 'en',
  result: RESULT,
  created_at: '2026-09-04T00:00:00Z',
  completed_at: '2026-09-04T00:02:00Z',
};

async function signIn(page: Page, language: string) {
  await page.addInitScript((lang) => {
    try {
      localStorage.setItem('myrehab_lang', lang as string);
      localStorage.setItem('uz.lang', lang as string);
    } catch {
      /* a private window; the assertions below still hold */
    }
  }, language);
  if (!LIVE_AUTH) return;
  await page.goto('/login', { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('input[name="phone"]');
  await page.waitForTimeout(1500); // hydration: a click before it lands submits nothing
  await page.fill('input[name="phone"]', PHONE);
  await page.fill('input[type="password"]', PASSWORD);
  await page.click('button[type="submit"]');
  await page.waitForURL((url) => !url.pathname.endsWith('/login'), { timeout: 60_000 });
}

for (const [language, copy] of Object.entries(LOCALES)) {
  test(`the plan shows regression, dosing frequency, instructions, the pain ceiling and the safety alert in ${language}`, async ({
    page,
  }) => {
    test.setTimeout(180_000);

    await page.route(new RegExp(`/plans/jobs/${JOB_ID}(\\?|$)`), (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(JOB),
      }),
    );

    await signIn(page, language);
    await page.goto(`/dashboard/composer?job_id=${JOB_ID}`, { waitUntil: 'domcontentloaded' });
    /* WAIT FOR THE PLAN, NOT FOR A CLOCK. A fixed 4s sleep was enough on a warm
       dev server and not on a cold one, so this test failed exactly when it ran
       FIRST in a large suite — the run that compiles the composer route — and
       passed on its own and on every re-run. A flaky guard on clinical content
       is worse than no guard, because it teaches its own failures to be
       ignored. The phase heading is the first thing the workspace paints from
       the job response, so its arrival is the condition the sleep was standing
       in for.

       A CSS locator, not `getByRole`: a collapsed accordion body carries
       `hidden`, which takes its subtree out of the accessibility tree, so a
       role query finds nothing even with `state: 'attached'`. The assertions
       below read `textContent` for the same reason. */
    await page
      .locator('[data-phase-name]')
      .first()
      .waitFor({ state: 'attached', timeout: 90_000 });

    // `textContent`, not `innerText`. Every accordion body is rendered and
    // carries `hidden` when the section is collapsed, so the content is in the
    // document and one click away — which is the question being asked here.
    // Clicking each panel open first is what made this time out, and it tested
    // the accordion rather than the fields.
    const body = await page.evaluate(() => document.body.textContent ?? '');

    expect(body, 'regression criteria are not on the review screen').toContain(REGRESSION);

    // Labels, in the language under test — so a value rendered under an English
    // heading in a Russian plan fails here rather than passing as "present".
    for (const key of ['planPhaseRegress']) {
      expect(copy[key], `${language} is missing ${key}`).toBeTruthy();
      expect(body, `${language}: the ${key} label is not on screen`).toContain(copy[key]);
    }

    // The bounded dosing integer, not the prose beside it.
    expect(body, 'days_per_week is not rendered').toContain(
      copy.planExDaysPerWeek.replace('{n}', String(DAYS_PER_WEEK)),
    );

    // How to perform, the pain ceiling and the safety alert — each value and
    // its label in the language under test.
    expect(body, 'exercise instructions are not on the review screen').toContain(INSTRUCTIONS);
    expect(body, 'the pain ceiling is not on the review screen').toContain(`${STOP_PAIN}/10`);
    expect(body, 'the safety alert is not on the review screen').toContain(ALERT);
    expect(body, 'the safety alert detail is not on the review screen').toContain(ALERT_DETAIL);
    for (const key of ['planExInstructions', 'planExStopPain', 'planSafetyAlerts']) {
      expect(copy[key], `${language} is missing ${key}`).toBeTruthy();
      expect(body, `${language}: the ${key} label is not on screen`).toContain(copy[key]);
    }
  });
}
