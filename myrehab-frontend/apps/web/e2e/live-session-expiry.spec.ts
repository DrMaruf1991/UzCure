/**
 * LIVE session-expiry behaviour on the deployed plan screen (real Chrome, staging).
 *
 * The doctor opens a plan, starts an edit and types; the session's cookies are then
 * removed (the browser-side equivalent of an expired access token whose refresh is
 * gone); Save is pressed. Required: within 20 s the workspace shows "Your session
 * expired — sign in again" (never a spinner), says the unsaved edit is kept, and after
 * signing in again the same page reopens the editor with the typed text. Read-only for
 * the plan: the save is refused by the server (401) and nothing is written.
 */
import { expect, test, type BrowserContext } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const WEB = process.env.PLAYWRIGHT_BASE_URL ?? "";
const API = process.env.NEXT_PUBLIC_API_BASE_URL ?? "";
const JOB = process.env.PROBE_JOB ?? "";
const OUT = join(process.env.CAPTURE_DIR ?? "test-results/ux-capture", "session-expiry");

test.skip(!WEB.includes("staging.uzcure.com") || !API.includes("api-staging.uzcure.com") || !JOB, "live staging only, with PROBE_JOB");
test.setTimeout(240_000);

async function signIn(context: BrowserContext) {
  const page = await context.newPage();
  await page.goto(`${WEB}/build.json`);
  const status = await page.evaluate(
    async ({ api }) => (await fetch(`${api}/auth/workspace-access`, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ role: "doctor" }) })).status,
    { api: API },
  );
  await page.close();
  expect(status).toBe(200);
}

test("an expired session says so, keeps the unsaved draft and restores it after sign-in", async ({ browser }) => {
  mkdirSync(OUT, { recursive: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  await context.addInitScript(() => { try { localStorage.setItem("uzcure.lang", "en"); } catch { /* ignore */ } });
  await signIn(context);
  const page = await context.newPage();
  const url = `${WEB}/dashboard/composer?job_id=${JOB}`;
  await page.goto(url);
  await expect(page.locator("[data-plan-facts]")).toBeVisible({ timeout: 60_000 });

  const typed = `Session expiry probe ${Date.now()}`;
  await page.locator('[data-plan-nav="goals"]').click();
  await page.locator('[data-edit-add="goals"]').first().click();
  const form = page.locator('[data-section-form="goals"]');
  await form.locator('[name="text"]').fill(typed);
  await page.screenshot({ path: join(OUT, "01-draft-typed.png") });

  // The session ends underneath the open editor.
  await context.clearCookies();
  const t0 = Date.now();
  await form.locator('button[type="submit"]').click();

  // Never a spinner: within 20 s the workspace states the expiry and the kept draft.
  const state = page.locator("[data-session-ended]");
  await expect(state).toBeVisible({ timeout: 20_000 });
  const elapsed = Date.now() - t0;
  await expect(state).toContainText(/session expired/i);
  await expect(state).toHaveAttribute("data-draft-kept", "true");
  await expect(state.getByRole("link", { name: /sign in/i })).toBeVisible();
  await expect(page.locator("[aria-busy='true']")).toHaveCount(0);
  await page.screenshot({ path: join(OUT, "02-session-expired.png") });

  // Sign in again in the same tab; the page restores the editor with the typed text.
  await signIn(context);
  await page.goto(url);
  await expect(page.locator("[data-plan-facts]")).toBeVisible({ timeout: 60_000 });
  await page.locator('[data-plan-nav="goals"]').click();
  await expect(page.locator('[data-section-form="goals"] [name="text"]')).toHaveValue(typed, { timeout: 15_000 });
  await page.screenshot({ path: join(OUT, "03-draft-restored.png") });
  // Cancel: the draft is discarded, nothing was written.
  await page.locator('[data-section-form="goals"] button[type="button"]', { hasText: /cancel/i }).click();
  await expect(page.locator('[data-section-form="goals"]')).toHaveCount(0);
  console.log(`session-expiry: state shown after ${elapsed} ms`);
  await context.close();
});
