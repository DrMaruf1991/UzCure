import { readFileSync } from 'node:fs';
import { expect, test, type Browser, type BrowserContext, type Page } from '@playwright/test';

import { requireApiBase } from './support/production-barrier';
import { sessionContextBody } from './support/session-context';
import { workspaceStorageState } from './support/workspace-session';

/* The patient's Today speaks the reader's language in every plan state.
 *
 * THE DEFECT THIS GUARDS (reproduced LIVE on preview, 2026-10-08). GET
 * /dashboard/today answers a patient with no plan with
 *   {"tasks":[],"completed":0,"total":0,"streak":0,"has_plan":false,
 *    "message":"No active plan found"}
 * and the deployed web (8fc623db) showed, in Uzbek, the title "Faol reja yoʻq"
 * over the description "No active plan found". The same rendering rule — the
 * server's prose first, the reader's own copy only as a fallback — covered
 * every state of the page (patient-today.tsx at 8fc623db):
 *   :1276 data.message            no plan        (plan_slicer.py:77)
 *   :1291 data.safety_hold_reason a safety hold  (plan_slicer.py get_execution_hold)
 *   :1302 data.pause_reason       a paused plan  (a code: "pain_flare", plans.py:952)
 *   :1303 data.message            a paused plan  (plan_slicer.py:86)
 *   :1361 data.rest_message       a rest day     (plan_visibility.py:76 column default)
 *   :1374 data.message            nothing today
 *   :1411 data.ramp_up_note       a gentle start (plan_slicer.py:127)
 * Every one of them is English the server wrote for a human, or a raw code;
 * none is clinician-authored content. The server sends the same facts as
 * structured fields (has_plan, is_paused + the pause code, day_type,
 * ramp_up_day/ramp_up_total, safety_alerts[type,value,threshold]).
 *
 * For every state, in all four languages, this asserts the visible page holds
 * NONE of the server's English and DOES hold the reader's own copy, built from
 * the corpus (src/locales/*.json) and the structured fields alone.
 *
 * Two targets, one spec:
 *   LIVE preview (what the patient's browser runs today) — real sign-in with
 *     the patient demo account, only the patient-Today data reads mocked:
 *       PLAYWRIGHT_BASE_URL=https://preview.uzcure.com
 *       NEXT_PUBLIC_API_BASE_URL=https://preview.uzcure.com/api
 *       UZCURE_NETWORK_ALLOW=preview.uzcure.com
 *       UZCURE_TEST_PATIENT_PHONE / UZCURE_TEST_PATIENT_PASSWORD
 *   LOCAL build (the playwright webServer) — every API read mocked, so the
 *     spec is hermetic: NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8123/api.
 *
 * Production protection blocks a user for 300 s after more than 20 API
 * requests in one second (rate_middleware.py BurstProtectionMiddleware). One
 * language loads at a time, each page settles before the next starts, and any
 * 429 or 5xx from the real server fails the test instead of passing quietly. */

const LIVE = /^https:\/\/preview\.uzcure\.com\/?$/.test(process.env.PLAYWRIGHT_BASE_URL ?? '');
const apiBase = requireApiBase();
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const LANGUAGES = ['en', 'ru', 'uz', 'uz-Cyrl'] as const;
type Language = (typeof LANGUAGES)[number];

const corpus = Object.fromEntries(
  LANGUAGES.map((language) => [language, JSON.parse(readFileSync(`src/locales/${language}.json`, 'utf8')) as Record<string, string>]),
) as Record<Language, Record<string, string>>;

function word(language: Language, key: string): string {
  const value = corpus[language][key];
  if (typeof value !== 'string' || !value) throw new Error(`${language}.json has no "${key}"`);
  return value;
}

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{(\w+)\}/g, (whole, name: string) => (name in values ? String(values[name]) : whole));
}

const normalize = (text: string) => text.replace(/\s+/g, ' ').trim();

/* The exact payloads the server writes (plan_slicer.get_patient_today and the
   DashboardTodayResponse schema), so the page meets what it meets in use. */
const BASE = { tasks: [], completed: 0, total: 0, streak: 0 };
const PLAN = { has_plan: true, plan_id: 7, plan_status: 'active', is_paused: false, date: '2026-10-08' };
const QUIET = {
  ramp_up_active: false,
  ramp_up_day: 0,
  ramp_up_total: 0,
  ramp_up_note: null,
  safety_hold: false,
  safety_hold_reason: null,
  safety_alerts: [],
  safety_review_update: null,
};
const RECOVERY_DEFAULT = 'Recovery day - rest is part of healing';
const ENTERED_PAUSE = 'Oilaviy safar, 12-oktabrgacha';
const AUTHORED_REST ='Bugun dam oling: kechqurun 10 daqiqa sekin yuring.';
const PAIN_REASON = "Pain exceeded this patient's approved plan threshold (5/10). Contact your care team before continuing exercises.";
const PAIN_ALERT = "Pain 7/10 exceeds this patient's plan threshold (5/10)";
const FLAG_REASON = '2 unresolved safety flag(s). Your care team needs to review before you continue.';
const ONE_FLAG_REASON = '1 unresolved safety flag(s). Your care team needs to review before you continue.';
const TASK = { id: 501, name: 'Tizzani bukish', sets: 2, reps: 8, status: 'pending' };

type State = {
  name: string;
  today: Record<string, unknown>;
  window?: Record<string, unknown>;
  /** Text that proves the state has rendered (already in the reader's language). */
  settledBy: (language: Language) => string;
  expected: (language: Language) => string[];
  forbidden: string[];
  /** Copy in the reader's language that would be untrue for this state. */
  forbiddenCopy?: (language: Language) => string[];
};

const STATES: State[] = [
  {
    name: 'no active plan',
    // Byte-for-byte what live preview returned for the patient demo account.
    today: { ...BASE, has_plan: false, message: 'No active plan found' },
    settledBy: (l) => word(l, 'statNoPlan'),
    expected: (l) => [word(l, 'statNoPlan'), word(l, 'ptEmptyTasksBody')],
    forbidden: ['No active plan found'],
  },
  {
    name: 'plan paused by the care team',
    today: { ...BASE, ...PLAN, plan_status: 'paused', is_paused: true, pause_reason: null, message: 'Your plan is paused. Take the time you need.' },
    settledBy: (l) => word(l, 'ptPlanPaused'),
    expected: (l) => [word(l, 'ptPlanPaused'), word(l, 'ptPlanPausedDesc')],
    forbidden: ['Your plan is paused. Take the time you need.', 'Take the time you need'],
  },
  {
    name: 'plan paused by the patient for a pain flare-up',
    // pause_reason is a code (plans.py valid_reasons), never prose.
    today: { ...BASE, ...PLAN, plan_status: 'paused', is_paused: true, pause_reason: 'pain_flare', message: 'Your plan is paused. Take the time you need.' },
    settledBy: (l) => word(l, 'ptPlanPaused'),
    expected: (l) => [word(l, 'ptPlanPaused'), fill(word(l, 'ptPausedByYouDesc'), { reason: word(l, 'ptPauseReason.pain_flare') })],
    forbidden: ['pain_flare', 'Your plan is paused. Take the time you need.'],
  },
  {
    name: 'plan paused with a reason a person typed',
    // Human-entered text is theirs: shown as written, under the reader's label.
    today: { ...BASE, ...PLAN, plan_status: 'paused', is_paused: true, pause_reason: ENTERED_PAUSE, message: 'Your plan is paused. Take the time you need.' },
    settledBy: (l) => word(l, 'ptPlanPaused'),
    expected: (l) => [word(l, 'ptPlanPaused'), fill(word(l, 'ptPauseReasonGiven'), { reason: ENTERED_PAUSE })],
    forbidden: ['Your plan is paused. Take the time you need.'],
  },
  {
    name: 'rest day with the column-default rest message',
    today: { ...BASE, ...PLAN, ...QUIET, day_type: 'rest', rest_message: RECOVERY_DEFAULT, progress: { total: 0, completed: 0, percentage: 0 } },
    settledBy: (l) => word(l, 'ptRestDay'),
    expected: (l) => [word(l, 'ptRestDay'), word(l, 'ptRestDayBody')],
    forbidden: [RECOVERY_DEFAULT],
  },
  {
    name: 'rest day with a clinician-authored rest message',
    // Clinical content in the plan's language is shown as written.
    today: { ...BASE, ...PLAN, ...QUIET, day_type: 'rest', rest_message: AUTHORED_REST, rest_message_authored: true, progress: { total: 0, completed: 0, percentage: 0 } },
    settledBy: (l) => word(l, 'ptRestDay'),
    expected: (l) => [word(l, 'ptRestDay'), AUTHORED_REST],
    forbidden: [RECOVERY_DEFAULT],
  },
  {
    name: 'gentle start (ramp-up) day',
    today: {
      ...BASE,
      ...PLAN,
      ...QUIET,
      day_type: 'exercise',
      rest_message: null,
      ramp_up_active: true,
      ramp_up_day: 2,
      ramp_up_total: 3,
      ramp_up_note: 'Day 2 of 3: reduced intensity',
      progress: { total: 1, completed: 0, percentage: 0 },
      tasks: [TASK],
      total: 1,
    },
    settledBy: () => TASK.name,
    expected: (l) => [fill(word(l, 'ptRampUpNote'), { day: 2, total: 3 })],
    forbidden: ['Day 2 of 3: reduced intensity'],
  },
  {
    name: 'safety hold: pain over the plan limit and unresolved safety flags',
    today: {
      ...BASE,
      ...PLAN,
      ...QUIET,
      day_type: 'exercise',
      rest_message: null,
      safety_hold: true,
      safety_hold_reason: FLAG_REASON,
      safety_alerts: [
        { type: 'pain_over_plan_threshold', severity: 'RED', value: 7, threshold: 5, message: PAIN_ALERT },
        { type: 'red_flag', severity: 'RED', value: 2, message: '2 red flag(s) triggered' },
      ],
      progress: { total: 1, completed: 0, percentage: 0 },
    },
    settledBy: (l) => word(l, 'ptSafetyHoldTitle'),
    expected: (l) => [
      word(l, 'ptSafetyHoldTitle'),
      fill(word(l, 'ptHoldPainOverLimit'), { value: 7, threshold: 5 }),
      fill(word(l, 'ptHoldSafetyFlags'), { count: 2 }),
    ],
    forbidden: [FLAG_REASON, PAIN_REASON, PAIN_ALERT, '2 red flag(s) triggered'],
  },
  {
    name: 'safety hold because the safety check itself could not run (server fails closed)',
    // The server holds the day when it cannot read the safety state. The reader is told
    // that, not that their care team "is reviewing recent readings".
    today: {
      ...BASE,
      ...PLAN,
      ...QUIET,
      day_type: 'exercise',
      rest_message: null,
      safety_hold: true,
      safety_hold_reason: "Today's safety check could not be completed. Contact your care team before continuing exercises.",
      safety_alerts: [{ type: 'safety_check_unavailable', severity: 'RED', message: 'Safety check could not be completed' }],
      progress: { total: 1, completed: 0, percentage: 0 },
    },
    settledBy: (l) => word(l, 'ptSafetyHoldTitle'),
    expected: (l) => [word(l, 'ptSafetyHoldTitle'), word(l, 'ptHoldSafetyCheckUnavailable')],
    forbiddenCopy: (l) => [word(l, 'ptSafetyHoldBody')],
    forbidden: ['Safety check could not be completed'],
  },
  {
    name: 'safety hold with an alert type the web does not know',
    // Fail closed: the hold stays, in the reader's language, never in English.
    today: {
      ...BASE,
      ...PLAN,
      ...QUIET,
      day_type: 'exercise',
      rest_message: null,
      safety_hold: true,
      safety_hold_reason: 'Resting heart rate 128 bpm is above the plan limit. Contact your care team.',
      safety_alerts: [{ type: 'heart_rate_over_plan_limit', severity: 'RED', value: 128, threshold: 110, message: 'Resting heart rate 128 bpm' }],
      progress: { total: 1, completed: 0, percentage: 0 },
    },
    settledBy: (l) => word(l, 'ptSafetyHoldTitle'),
    expected: (l) => [word(l, 'ptSafetyHoldTitle'), word(l, 'ptSafetyHoldBody')],
    forbidden: ['Resting heart rate 128 bpm is above the plan limit. Contact your care team.', 'Resting heart rate 128 bpm'],
  },
  {
    name: 'safety hold read from the window when today is truncated (legacy contract)',
    today: { ...BASE },
    window: {
      has_plan: true,
      plan_id: 7,
      plan_status: 'active',
      is_paused: false,
      window_days: 1,
      max_window_days: 14,
      safety_hold: true,
      days: [
        {
          date: '2026-10-08',
          is_today: true,
          tasks: [],
          safety_hold: true,
          safety_hold_reason: ONE_FLAG_REASON,
          safety_alerts: [{ type: 'red_flag', severity: 'RED', value: 1, message: '1 red flag(s) triggered' }],
        },
      ],
    },
    settledBy: (l) => word(l, 'ptSafetyHoldTitle'),
    expected: (l) => [word(l, 'ptSafetyHoldTitle'), fill(word(l, 'ptHoldSafetyFlags'), { count: 1 })],
    forbidden: [ONE_FLAG_REASON, '1 red flag(s) triggered'],
  },
  {
    name: 'nothing scheduled today (not a rest day)',
    today: { ...BASE, ...PLAN, ...QUIET, day_type: null, rest_message: null, message: 'Nothing is scheduled for today.', progress: { total: 0, completed: 0, percentage: 0 } },
    settledBy: (l) => word(l, 'statNoTasksToday'),
    expected: (l) => [word(l, 'statNoTasksToday'), word(l, 'ptNoExercisesBody')],
    forbidden: ['Nothing is scheduled for today.'],
  },
];

const json = (body: unknown) => ({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });

/** The patient-Today data reads, answered with the state under test. */
async function mockTodayReads(target: BrowserContext, state: State) {
  await target.route(/\/api\/dashboard\/today(\?|$)/, (route) => route.fulfill(json(state.today)));
  await target.route(/\/api\/dashboard\/window(\?|$)/, (route) =>
    route.fulfill(json(state.window ?? { has_plan: true, is_paused: false, safety_hold: false, days: [] })),
  );
  await target.route(/\/api\/patients\/me(\?|$)/, (route) => route.fulfill(json({ doctor_name: null })));
  await target.route(/\/api\/plans\/my\/current(\?|$)/, (route) => route.fulfill(json({ plan: { output_language: null } })));
  await target.route(/\/api\/patient-medications\/my(\?|$)/, (route) => route.fulfill(json({ medications: [] })));
}

/** LOCAL only: the session a signed-in patient has, so no backend is needed. */
async function mockPatientSession(target: BrowserContext) {
  // Registered first, so every specific route below takes precedence.
  await target.route('**/api/**', (route) => route.fulfill({ status: 404, contentType: 'application/json', body: '{"detail":"Not mocked"}' }));
  await target.route(/\/api\/auth\/session-context(\?|$)/, (route) =>
    route.fulfill(json(sessionContextBody('patient', { user_id: 77, display_name: 'Demo Patient' }))),
  );
  await target.route(/\/api\/auth\/me(\?|$)/, (route) => route.fulfill(json({ id: 77, full_name: 'Demo Patient', role: 'patient' })));
}

async function contextFor(browser: Browser, language: Language): Promise<BrowserContext> {
  const context = LIVE
    ? await browser.newContext({ storageState: await workspaceStorageState(browser, 'patient', apiBase, basePath) })
    : await browser.newContext();
  await context.addInitScript((value) => {
    try {
      localStorage.setItem('myrehab_lang', value);
    } catch {
      /* storage unavailable */
    }
  }, language);
  if (!LIVE) await mockPatientSession(context);
  return context;
}

type ServerAnswer = { at: number; status: number; path: string };

async function visit(page: Page, state: State, language: Language, answers: ServerAnswer[]) {
  page.on('response', (response) => {
    const url = new URL(response.url());
    // Only answers the real server gave: a fulfilled mock has no server timing.
    if (!url.pathname.startsWith('/api/')) return;
    if (response.request().resourceType() !== 'fetch' && response.request().resourceType() !== 'xhr') return;
    void response.serverAddr().then((addr) => {
      if (addr) answers.push({ at: Date.now(), status: response.status(), path: url.pathname });
    });
  });
  await page.goto(`${basePath}/dashboard/patient-today`, { waitUntil: 'domcontentloaded' });
  // Soft: a page that never settles is reported with what it did show.
  await expect.soft(page.locator('html'), `${state.name}: html[lang]`).toHaveAttribute('lang', language, { timeout: 20_000 });
  const main = page.locator('main').first();
  // Settled: the Today skeleton is gone and the state's own text is on screen.
  await expect.soft(main.locator('[aria-busy="true"]'), `${state.name} | ${language}: still loading`).toHaveCount(0, { timeout: 30_000 });
  await expect.soft(main, `${state.name} | ${language}: the state never rendered`).toContainText(state.settledBy(language), { timeout: 30_000 });
  // Let late chrome reads finish before the next language starts.
  await page.waitForLoadState('networkidle', { timeout: 15_000 }).catch(() => undefined);
  return normalize(await main.innerText());
}

/* ONE test, every state inside it as a step, assertions soft: a single
   sign-in serves the whole run (a failed test restarts the worker and signs in
   again), and the report lists every state that fails, not just the first. */
test("patient Today speaks the reader's language in every plan state", async ({ browser }) => {
  test.setTimeout(900_000);
  const answers: ServerAnswer[] = [];
  for (const state of STATES) {
    await test.step(state.name, async () => {
      for (const language of LANGUAGES) {
        const context = await contextFor(browser, language);
        try {
          await mockTodayReads(context, state);
          const page = await context.newPage();
          const text = await visit(page, state, language, answers);
          console.log(`[${state.name} | ${language}] ${text.slice(0, 600)}`);
          for (const english of state.forbidden) {
            expect.soft(text, `${state.name} | ${language}: the server's own text "${english}" is on the page`).not.toContain(normalize(english));
          }
          for (const untrue of state.forbiddenCopy?.(language) ?? []) {
            expect.soft(text, `${state.name} | ${language}: untrue copy "${untrue}" is on the page`).not.toContain(normalize(untrue));
          }
          for (const copy of state.expected(language)) {
            expect.soft(text, `${state.name} | ${language}: the reader's copy "${copy}" is missing`).toContain(normalize(copy));
          }
        } finally {
          await context.close();
        }
        // One language at a time, well under the burst limit.
        await new Promise((resolve) => setTimeout(resolve, 1_500));
      }
    });
  }
  if (LIVE) {
    const refused = answers.filter((answer) => answer.status === 429 || answer.status >= 500);
    const perSecond = new Map<number, number>();
    for (const answer of answers) perSecond.set(Math.floor(answer.at / 1000), (perSecond.get(Math.floor(answer.at / 1000)) ?? 0) + 1);
    console.log(`[live] real API answers ${answers.length}, busiest second ${Math.max(0, ...perSecond.values())}, refused ${JSON.stringify(refused)}`);
    expect(refused, 'the real server refused or failed a read').toEqual([]);
  }
});
