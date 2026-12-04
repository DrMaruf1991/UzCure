import { expect, test } from "@playwright/test";

import { workspaceContext } from "./support/workspace-session";

const apiBase = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api").replace(/\/$/, "");
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

/**
 * A failed clinical fetch must never be silent on the patient's Today page.
 *
 * components/uz/patient-today.tsx loads four endpoints together and wraps three
 * of them in `.catch(() => null)`. One, `/plans/my/current`, is the patient's
 * approved plan (it carried the stop-and-get-help instructions and monitoring
 * targets until 2026-10-01).
 *
 * Before the fix this guard protects, a failure of that ONE request was
 * swallowed: activeCarePlan stayed null, the render passed `?? []` into
 * SafetyScreening, and SafetyScreening returns null for an empty list. So
 * "your safety instructions failed to load" and "you have no safety
 * instructions" produced an identical page.
 *
 * Measured on production before the fix, blocking only that request:
 *
 *     baseline   3099 chars, safety panel present, 7 number inputs, no warning
 *     degraded   2242 chars, safety panel GONE,    5 number inputs, NO WARNING
 *
 * With the warning removed again to prove this guard bites, the degraded page
 * rendered four exercises, per-exercise instructions, medication times and an
 * SOS button -- and no stop criteria anywhere. That is what a patient would have
 * followed.
 *
 * Both directions are asserted. A page that warns on every visit is as useless
 * as one that never warns, so the healthy case must stay quiet.
 *
 * Uses workspaceContext() rather than its own sign-in: /auth/workspace-access is
 * limited per IP, and an extra sign-in here reintroduces the 429s that
 * support/workspace-session.ts exists to prevent.
 */
test.describe("patient safety degradation is never silent", () => {
  test("a failed care-plan fetch tells the patient instead of dropping the safety panel", async ({ browser }) => {
    const context = await workspaceContext(browser, "patient", apiBase, basePath, "en");
    try {
      const page = await context.newPage();

      // Healthy: the page must NOT cry wolf.
      await page.goto(`${basePath}/dashboard/patient-today`, { waitUntil: "domcontentloaded" });
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      await expect(page.locator("main")).not.toContainText(/approved plan could not be loaded/i);

      // Degraded: fail only the care-plan request.
      let blocked = 0;
      await page.route("**/plans/my/current*", async (route) => {
        blocked += 1;
        await route.abort("failed");
      });
      await page.goto(`${basePath}/dashboard/patient-today`, { waitUntil: "domcontentloaded" });
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();

      // The failure must be stated, not swallowed.
      await expect(page.locator("main")).toContainText(/approved plan could not be loaded/i);
      expect(blocked, "the care-plan request should have been intercepted").toBeGreaterThan(0);

      await page.unroute("**/plans/my/current*");
    } finally {
      await context.close();
    }
  });
});
