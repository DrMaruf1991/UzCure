import { expect, test, type Page } from "@playwright/test";
import { requireApiBase } from "./support/production-barrier";

import { workspaceContext } from "./support/workspace-session";

const apiBase = requireApiBase();
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

/**
 * Patient Today on the REAL `/dashboard/today` contract.
 *
 * THE DEFECT. The backend's response_model (schemas/dashboard.py:7
 * DashboardTodayResponse) strips every key PlanSlicer.get_patient_today returns
 * except tasks/completed/total/streak. On the local stack a patient with no plan
 * receives {"tasks":[],"completed":0,"total":0,"streak":0}. The page therefore
 * never saw has_plan/is_paused/safety_hold and showed "0% Complete · No tasks ·
 * No tasks scheduled for today — if you expected some, message your care team"
 * to a patient with NO plan. A paused plan and a HELD day (tasks deliberately
 * withheld for safety) arrive the same way. The existing
 * patient-today-state-primitives spec mocks the untruncated payload, so it
 * passed while the real wire could never reach those branches.
 *
 * The page now reads the plan-level flags from GET /dashboard/window (served by
 * the same slicer, untruncated) whenever today's payload does not state
 * has_plan, and shows no completion percentage when nothing is scheduled.
 * Backend root: coord/requests/backend-o1-dashboard-today-truncated.md.
 */

const NO_PLAN: Record<string, string> = {
  en: "No active plan",
  ru: "Нет активного плана",
  uz: "Faol reja yoʻq",
  "uz-Cyrl": "Фаол режа йўқ",
};

const TRUNCATED = { tasks: [], completed: 0, total: 0, streak: 0 };

async function mockToday(page: Page, windowPayload: unknown) {
  await page.route("**/dashboard/today", (r) => r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(TRUNCATED) }));
  await page.route("**/dashboard/window?days=1", (r) => r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(windowPayload) }));
  await page.route("**/plans/my/current", (r) => r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ status: "active", plan: {} }) }));
}

async function openToday(page: Page) {
  await page.goto(`${basePath}/dashboard/patient-today`, { waitUntil: "domcontentloaded" });
  const main = page.locator("main");
  await expect(main.locator('[aria-busy="true"]')).toHaveCount(0, { timeout: 20_000 });
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  return main;
}

test.describe("patient today on the truncated /dashboard/today contract", () => {
  for (const lang of ["en", "ru", "uz", "uz-Cyrl"] as const) {
    test(`unstubbed: the synthetic patient without a plan is told so (${lang})`, async ({ browser }) => {
      const context = await workspaceContext(browser, "patient", apiBase, basePath, lang);
      try {
        const page = await context.newPage();
        const active = page.waitForResponse((r) => r.url().includes("/plans/my/current"));
        const main = await openToday(page);
        const activePayload = await (await active).json();
        test.skip(activePayload.status !== "no_plan", "the synthetic patient has an active plan now; the no-plan case needs a patient without one");
        await expect(main).toContainText(NO_PLAN[lang]);
        await expect(main).not.toContainText("%");
      } finally {
        await context.close();
      }
    });
  }

  test("truncated today + paused plan → the paused state, not 'no tasks'", async ({ browser }) => {
    const context = await workspaceContext(browser, "patient", apiBase, basePath, "en");
    try {
      const page = await context.newPage();
      await mockToday(page, { has_plan: true, plan_id: 71, plan_status: "paused", is_paused: true, window_days: 0, max_window_days: 0, safety_hold: false, days: [] });
      const main = await openToday(page);
      await expect(main).toContainText(/paused/i);
      await expect(main).not.toContainText("No tasks scheduled for today");
      await expect(main).not.toContainText("%");
    } finally {
      await context.close();
    }
  });

  test("truncated today + held day → a role=alert hold with the server's reason", async ({ browser }) => {
    const context = await workspaceContext(browser, "patient", apiBase, basePath, "en");
    try {
      const page = await context.newPage();
      const reason = "O1 Your blood pressure reading this morning needs review by your doctor before exercise.";
      await mockToday(page, {
        has_plan: true, plan_id: 72, plan_status: "active", is_paused: false, window_days: 1, max_window_days: 7, safety_hold: true,
        days: [{ date: "2026-09-17", safety_hold: true, safety_hold_reason: reason, tasks: [] }],
      });
      const main = await openToday(page);
      await expect(main.getByRole("alert").filter({ hasText: reason })).toBeVisible();
      await expect(main).not.toContainText("No tasks scheduled for today");
    } finally {
      await context.close();
    }
  });

  test("an untruncated payload is trusted as-is (no window request)", async ({ browser }) => {
    const context = await workspaceContext(browser, "patient", apiBase, basePath, "en");
    try {
      const page = await context.newPage();
      let windowRequests = 0;
      await page.route("**/dashboard/window**", (r) => { windowRequests += 1; return r.continue(); });
      await page.route("**/dashboard/today", (r) => r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ has_plan: false, message: "No active plan found" }) }));
      const main = await openToday(page);
      await expect(main).toContainText(NO_PLAN.en);
      expect(windowRequests).toBe(0);
    } finally {
      await context.close();
    }
  });
});
