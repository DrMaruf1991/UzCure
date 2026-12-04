import { expect, test, type Page } from "@playwright/test";
import { sessionContextBody } from "./support/session-context";

/* The landing page reads the session once. SessionProvider (dashboard layout)
 * already fetches /auth/session-context; DashboardGate used to fetch it again. */

async function mockSession(page: Page, status: number, body: Record<string, unknown> = {}) {
  const counter = { reads: 0 };
  await page.route("**/api/**", (route) => route.fulfill({ status: 200, contentType: "application/json", body: "{}" }));
  await page.route("**/api/auth/me", (route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ id: 1, user_id: 1, full_name: "Dr Preview" }) }));
  await page.route("**/api/auth/session-context", (route) => {
    counter.reads += 1;
    return route.fulfill({ status, contentType: "application/json", body: JSON.stringify(status === 200 ? sessionContextBody("doctor", { authenticated: true, ...body }) : {}) });
  });
  return counter;
}

test("reads the session once and lands on the role workspace", async ({ page }) => {
  const counter = await mockSession(page, 200);
  await page.goto("/dashboard");
  await expect(page).toHaveURL(/\/dashboard\/today$/);
  await page.waitForLoadState("networkidle");
  expect(counter.reads).toBe(1);
});

test("signed out", async ({ page }) => {
  await mockSession(page, 401);
  await page.goto("/dashboard");
  await expect(page.getByRole("link", { name: /sign in securely/i })).toBeVisible();
  await expect(page).toHaveURL(/\/dashboard$/);
});

test("must change password", async ({ page }) => {
  await mockSession(page, 200, { must_change_password: true });
  await page.goto("/dashboard");
  const welcome = page.getByRole("heading", { name: /welcome back/i });
  /* Never the ready view: check the heading on every poll until the URL reaches /password-change. */
  await expect.poll(async () => {
    if (await welcome.isVisible()) throw new Error("ready view shown to a must-change-password session");
    return page.url();
  }, { timeout: 15_000, intervals: [25] }).toMatch(/\/password-change/);
});
