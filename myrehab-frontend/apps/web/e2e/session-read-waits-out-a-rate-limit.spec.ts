import { expect, test } from "@playwright/test";
import { mockRehabApi, PATIENT_ID } from "./fixtures/rehab-generation";
import { sessionContextBody } from "./support/session-context";
import en from "../src/locales/en.json";

/* A RATE LIMIT ON THE SESSION READ IS WAITED OUT, NOT A DEAD WORKSPACE.
 *
 * Found live on staging (2026-10-01, web f273eb55): four generations in
 * parallel for one doctor, and one page's GET /auth/session-context answered
 * 429. SessionProvider (components/uz/session.tsx) treated every non-OK
 * answer as an error, so the whole workspace became "We could not load this
 * information." and never asked again, although the job it was showing
 * succeeded. A 429 says "ask again after Retry-After"; the job poll already
 * obeys that. The session read is the one read whose failure blanks every
 * panel, so it must obey it too. */

const API = "**/api/auth/session-context";

test("a 429 on the session read is asked again after Retry-After, and the workspace opens", async ({ page }) => {
  await mockRehabApi(page);
  const reads: Array<{ at: number; status: number }> = [];
  // Registered after mockRehabApi, so it answers the session read first.
  await page.route(API, async (route) => {
    const status = reads.length === 0 ? 429 : 200;
    reads.push({ at: Date.now(), status });
    if (status === 429) {
      await route.fulfill({ status, headers: { "Retry-After": "1", "Access-Control-Expose-Headers": "Retry-After" }, contentType: "application/json", body: JSON.stringify({ success: false, error: { code: "RATE_LIMITED" } }) });
      return;
    }
    await route.fulfill({ status, contentType: "application/json", body: JSON.stringify(sessionContextBody("doctor")) });
  });
  await page.goto(`/dashboard/composer?patient_id=${PATIENT_ID}`);
  await expect(page.locator('[data-screen="input"]')).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText(en.sharedStateLoadErrorTitle, { exact: true })).toHaveCount(0);
  expect(reads.map((r) => r.status).slice(0, 2)).toEqual([429, 200]);
  expect(reads[1].at - reads[0].at, "not asked again before Retry-After").toBeGreaterThanOrEqual(950);
});

test("a session read that stays rate limited ends in the load error, after a bounded wait", async ({ page }) => {
  await mockRehabApi(page);
  let count = 0;
  await page.route(API, async (route) => {
    count += 1;
    await route.fulfill({ status: 429, headers: { "Retry-After": "1", "Access-Control-Expose-Headers": "Retry-After" }, contentType: "application/json", body: "{}" });
  });
  await page.goto(`/dashboard/composer?patient_id=${PATIENT_ID}`);
  await expect(page.getByText(en.sharedStateLoadErrorTitle, { exact: true })).toBeVisible({ timeout: 30_000 });
  expect(count, "the retries are bounded").toBeLessThanOrEqual(4);
});
