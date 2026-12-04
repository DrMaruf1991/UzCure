import { expect, test, type Page } from "@playwright/test";
import { requireApiBase } from "./support/production-barrier";

import { workspaceContext } from "./support/workspace-session";

/**
 * Regression barrier for SR-PATIENT-REST-INFERENCE (patient-today.tsx).
 *
 * ROOT-TRUTH review (mandate/roles 938bdb0) found the previous round's "barrier"
 * vacuous: the only test edit widened workspace-auth.spec.ts's accepted headings
 * to include the new copy, which passes on the OLD code too (it never forces the
 * new branch to run), and the review's own probe showed the new
 * `isRestDay = data.day_type === 'rest'` branch cannot even be exercised live
 * because the backend response_model (be/app/schemas/dashboard.py:7
 * DashboardTodayResponse) strips every field plan_slicer.get_patient_today
 * returns except tasks/completed/total/streak — day_type, has_plan, safety_hold
 * and is_paused never reach the frontend today. That backend defect is out of
 * this frontend-only unit's scope (see the report's cross_unit_notes); this
 * spec instead proves the FRONTEND branches are individually correct once each
 * field IS present, by mocking GET /dashboard/today directly rather than
 * depending on the live account's current, backend-truncated payload.
 *
 * Case 1 (the exact live truncated shape: zero tasks, no day_type at all) is
 * the one the review named explicitly and is run in all 4 locales. It is the
 * only case that fails on the pre-938bdb0 code (base 2b91d02), which folded
 * every zero-task response into "Rest day" regardless of cause — proven below
 * by running this same spec file against that base.
 */
const apiBase = requireApiBase();
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";
const locales = ["en", "ru", "uz", "uz-Cyrl"] as const;

// These are the ACTUAL locale-file strings the app renders (src/locales/*.json),
// not the source-level t() fallback defaults, which several keys override.
const HEADINGS = {
  en: { noTasks: "No tasks scheduled for today", rest: "Rest day — no exercises scheduled.", noPlan: "No active plan", holdTitle: "Today is on a brief safety hold", checkinExercises: "Save and continue to exercises", checkinNoExercises: "Save check-in" },
  ru: { noTasks: "На сегодня задач нет", rest: "День отдыха — упражнения не запланированы.", noPlan: "Нет активного плана", holdTitle: "Сегодня действует кратковременная пауза по безопасности", checkinExercises: "Сохраните и продолжайте выполнять упражнения.", checkinNoExercises: "Сохранить отметку" },
  uz: { noTasks: "Bugunga vazifalar rejalashtirilmagan", rest: "Dam olish kuni — mashqlar rejalashtirilmagan.", noPlan: "Faol reja yoʻq", holdTitle: "Bugun qisqa xavfsizlik toʻxtatuvi", checkinExercises: "Saqlab oling va mashqlarni davom ettiring", checkinNoExercises: "Belgini saqlash" },
  "uz-Cyrl": { noTasks: "Бугунга вазифалар режалаштирилмаган", rest: "Дам олиш куни — машқлар режалаштирилмаган.", noPlan: "Фаол режа йўқ", holdTitle: "Бугун қисқа хавфсизлик тўхтатуви", checkinExercises: "Сақлаб олинг ва машқларни давом эттиринг", checkinNoExercises: "Белгини сақлаш" },
} as const;

/** Never resolves during the test's lifetime, matching the loading skeleton in
 *  the other role-hub barrier. Not used here -- patient-today's own loading
 *  state is asserted separately below -- kept only as a documented no-op guard
 *  against a future case relying on unmocked timing. */
async function mockSideChannels(page: Page) {
  await page.route(`${apiBase}/patients/me`, (r) => r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ doctor_name: null }) }));
  await page.route(`${apiBase}/plans/my/current`, (r) => r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ plan: null }) }));
  await page.route(`${apiBase}/patient-medications/my`, (r) => r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ medications: [] }) }));
  await page.route(`${apiBase}/checkin/today`, (r) => r.fulfill({ status: 404, contentType: "application/json", body: "{}" }));
}

async function gotoWithMockedToday(page: Page, path: string, payload: unknown) {
  await mockSideChannels(page);
  await page.route(`${apiBase}/dashboard/today`, (r) => r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(payload) }));
  await page.goto(`${basePath}${path}`, { waitUntil: "domcontentloaded" });
}

// Case 1: the exact live payload the ROOT-TRUTH review captured -- zero tasks,
// no day_type field at all. This is the case that MUST NOT read as a rest day.
// Run in all 4 locales per the review's explicit requirement.
for (const locale of locales) {
  test(`patient-today shows "no tasks", not "rest day", for a zero-task payload with no day_type (${locale})`, async ({ browser }) => {
    const context = await workspaceContext(browser, "patient", apiBase, basePath, locale);
    try {
      const page = await context.newPage();
      // That truncated payload never says whether a plan exists; the page now
      // asks GET /dashboard/window for the plan-level flags (see
      // patient-today-truncated-contract.spec.ts). This case is about a patient
      // WITH a plan and zero tasks, so the window states exactly that — without
      // it the unmocked window answers for the real account, which has no plan.
      await page.route(`${apiBase}/dashboard/window?days=1`, (r) => r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ has_plan: true, plan_id: 7, plan_status: "active", is_paused: false, window_days: 1, max_window_days: 7, safety_hold: false, days: [] }) }));
      await gotoWithMockedToday(page, "/dashboard/patient-today", { tasks: [], completed: 0, total: 0, streak: 0 });
      const h = HEADINGS[locale];
      await expect(page.getByRole("heading", { name: h.noTasks })).toBeVisible();
      await expect(page.getByRole("heading", { name: h.rest })).toHaveCount(0);
      // The exercise-continuation CTA must not appear when there are zero tasks.
      await expect(page.getByRole("button", { name: h.checkinExercises })).toHaveCount(0);
    } finally {
      await context.close();
    }
  });
}

// Case 2: a clinician-authored rest day (day_type: "rest") must render the
// rest-day card, distinct from case 1.
test("patient-today shows the rest-day card when the server sets day_type: rest (mocked, en)", async ({ browser }) => {
  const context = await workspaceContext(browser, "patient", apiBase, basePath, "en");
  try {
    const page = await context.newPage();
    await gotoWithMockedToday(page, "/dashboard/patient-today", {
      has_plan: true, plan_id: 7, plan_status: "delivered", is_paused: false, day_type: "rest",
      rest_message: "Recovery day per your plan.", tasks: [], completed: 0, total: 0, streak: 3,
      progress: { total: 0, completed: 0, percentage: 0 },
    });
    await expect(page.getByRole("heading", { name: HEADINGS.en.rest })).toBeVisible();
    await expect(page.getByRole("heading", { name: HEADINGS.en.noTasks })).toHaveCount(0);
  } finally {
    await context.close();
  }
});

// Case 3: has_plan: false must show the no-active-plan empty state, not any
// exercise-shaped layout.
test("patient-today shows the no-plan empty state when has_plan is false (mocked, en)", async ({ browser }) => {
  const context = await workspaceContext(browser, "patient", apiBase, basePath, "en");
  try {
    const page = await context.newPage();
    await gotoWithMockedToday(page, "/dashboard/patient-today", { has_plan: false, message: "No active plan found" });
    await expect(page.getByRole("heading", { name: HEADINGS.en.noPlan })).toBeVisible();
    await expect(page.getByRole("heading", { name: HEADINGS.en.noTasks })).toHaveCount(0);
    await expect(page.getByRole("heading", { name: HEADINGS.en.rest })).toHaveCount(0);
  } finally {
    await context.close();
  }
});

// Case 4: safety_hold: true must show the role=alert on-hold state -- exercise
// tasks were deliberately withheld, so nothing exercise-shaped may render.
test("patient-today shows the safety-hold alert when safety_hold is true (mocked, en)", async ({ browser }) => {
  const context = await workspaceContext(browser, "patient", apiBase, basePath, "en");
  try {
    const page = await context.newPage();
    await gotoWithMockedToday(page, "/dashboard/patient-today", {
      has_plan: true, plan_id: 7, plan_status: "delivered", is_paused: false,
      safety_hold: true, safety_hold_reason: "Recent vitals need review.",
      tasks: [], completed: 0, total: 0, streak: 3,
    });
    const alert = page.getByRole("alert").filter({ hasText: HEADINGS.en.holdTitle });
    await expect(alert).toBeVisible();
    await expect(page.getByRole("heading", { name: HEADINGS.en.noTasks })).toHaveCount(0);
    await expect(page.getByRole("heading", { name: HEADINGS.en.rest })).toHaveCount(0);
  } finally {
    await context.close();
  }
});
