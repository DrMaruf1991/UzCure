import { expect, test, type Page } from "@playwright/test";
import { workspaceStorageState } from "./support/workspace-session";
import { planFailureCopy } from "../src/lib/plan-failures";

/**
 * Failure/recovery states of the two clinical daily-driver flows (audit F35-1).
 *
 * The route audit proves the happy path; this proves the pages stay honest and
 * recoverable when their data does not arrive:
 *  - a failed primary load must render an alert with a working retry — never a
 *    blank screen, an infinite spinner, or a false-complete page;
 *  - patient-today with ONLY the approved-plan request failing must say the
 *    safety instructions are missing (a complete-looking page with no
 *    stop-and-get-help criteria once shipped exactly that way);
 *  - after the network recovers, the retry affordance must actually restore
 *    the flow without a full reload.
 */
const apiBase = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api").replace(/\/$/, "");

async function authorize(page: Page, role: "doctor" | "patient") {
  await page.addInitScript(() => localStorage.setItem("myrehab_lang", "uz"));
  const browser = page.context().browser();
  if (!browser) throw new Error("Playwright browser is unavailable");
  const storageState = await workspaceStorageState(
    browser,
    role,
    apiBase,
    process.env.NEXT_PUBLIC_BASE_PATH ?? "",
  );
  await page.context().addCookies(storageState.cookies);
}

// The ErrorState alert is the one carrying the retry button ("Qayta urinish");
// clinical dashboards legitimately render OTHER role=alert panels (urgent
// triage), so recovery is judged on this alert alone, not on alert count.
function errorAlert(page: Page) {
  return page.getByRole("alert").filter({ has: page.getByRole("button", { name: "Qayta urinish" }) });
}

async function expectErrorStateWithRetry(page: Page) {
  await expect(errorAlert(page).first()).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible(); // shell intact, not a blank screen
  await expect(page.locator('[aria-busy="true"]')).toHaveCount(0); // no infinite spinner
}

test("doctor today fails visibly and recovers via retry", async ({ page }) => {
  test.setTimeout(120_000);
  await authorize(page, "doctor");
  // Today is now built on GET /doctor/today (app.services.doctor_today);
  // the page's primary load fails when THAT request fails, not the retired
  // /triage/today ad hoc endpoint the previous static KPI page happened to
  // read from.
  await page.route(/\/doctor\/today/, (route) => route.abort("failed"));
  await page.goto("/dashboard/today", { waitUntil: "domcontentloaded" });
  await expectErrorStateWithRetry(page);
  await page.unroute(/\/doctor\/today/);
  await errorAlert(page).first().getByRole("button", { name: "Qayta urinish" }).click();
  await expect(errorAlert(page)).toHaveCount(0);
  await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
});

test("patient today fails visibly and recovers via retry", async ({ page }) => {
  test.setTimeout(120_000);
  await authorize(page, "patient");
  await page.route(/\/dashboard\/today/, (route) =>
    route.request().url().includes("/api/") ? route.abort("failed") : route.fallback(),
  );
  await page.goto("/dashboard/patient-today", { waitUntil: "domcontentloaded" });
  await expectErrorStateWithRetry(page);
  await page.unroute(/\/dashboard\/today/);
  await errorAlert(page).first().getByRole("button", { name: "Qayta urinish" }).click();
  await expect(errorAlert(page)).toHaveCount(0);
  await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
});

test("patient today with only the approved plan failing warns about missing safety instructions", async ({ page }) => {
  test.setTimeout(120_000);
  await authorize(page, "patient");
  await page.route(/\/plans\/my\/active/, (route) => route.abort("failed"));
  await page.goto("/dashboard/patient-today", { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  // The page must NOT read as complete: the danger notice names the gap.
  await expect(page.getByText(/Tasdiqlangan rejangizni yuklab boʻlmadi/)).toBeVisible();
  await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
});

test("doctor review maps a reason-qualified safety-interpretation failure", () => {
  expect(
    planFailureCopy("SAFETY_INTERPRETATION_BLOCKED:immediate_clinical_review_required"),
  ).toEqual({
    key: "composerRefusedSafetyImmediateReview",
    fallback:
      "This case requires immediate clinical review before rehabilitation planning can continue.",
  });
  expect(planFailureCopy("SAFETY_INTERPRETATION_BLOCKED:future_reason")).toEqual({
    key: "composerRefusedSafety",
    fallback: "A safety check stopped this plan before it was written.",
  });
});
