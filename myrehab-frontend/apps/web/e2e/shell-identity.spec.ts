/**
 * Recurrence barrier: the workspace header shows WHO is signed in.
 *
 * Root (reproduced in Chrome on the local stack, all seven roles, and on
 * staging): SessionProvider read display_name/full_name/name from
 * /auth/session-context, whose backend schema is deliberately profile-free
 * (AuthSessionContextResponse, "contains no profile or PHI fields"). The name
 * was therefore always null and the header's identity slot stayed invisible
 * for every user. The user's own name is now read from /auth/me.
 *
 * Asserted against the real API (no mocked session):
 *   - the header shows exactly the /auth/me full_name of the signed-in account,
 *     for each workspace the local Explore door opens;
 *   - the name arriving late never moves the language, theme or sign-out
 *     controls (LAY-007: no action moves under the pointer);
 *   - a failed profile read or a profile for a different user shows no name and
 *     no placeholder, and the workspace still renders (never fabricated).
 *
 * 2026-09-25: the account control and sign-out stay REACHABLE while no name is
 * known — the slot holds a neutral person glyph instead of being hidden, since
 * a hidden account menu left a signed-in user on a shared computer with no way
 * to sign out. Sign-out lives in the account menu only (2026-09-26: the
 * sidebar foot no longer repeats the person and its sign-out).
 * "No name" is asserted as the absence of the name, not as a hidden slot.
 */
import { expect, test, type Page } from "@playwright/test";
import { requireApiBase } from "./support/production-barrier";

const apiBase = requireApiBase();

const WORKSPACES = [
  { role: "doctor", landing: "/dashboard/today" },
  { role: "patient", landing: "/dashboard/patient-today" },
  { role: "nurse", landing: "/dashboard/nurse" },
  { role: "caregiver", landing: "/dashboard/caregiver" },
  { role: "clinic_admin", landing: "/dashboard/clinic" },
  { role: "gp", landing: "/dashboard/gp-today" },
] as const;

async function openWorkspace(page: Page, role: string) {
  await page.goto("/login");
  const status = await page.evaluate(
    async ([base, workspaceRole]) =>
      (
        await fetch(`${base}/auth/workspace-access`, {
          method: "POST",
          credentials: "include",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ role: workspaceRole }),
        })
      ).status,
    [apiBase, role] as const,
  );
  expect(status, `workspace-access ${role}`).toBe(200);
}

async function profileName(page: Page): Promise<string> {
  return page.evaluate(async (base) => {
    const response = await fetch(`${base}/auth/me`, { credentials: "include" });
    const me = (await response.json()) as { full_name?: string | null };
    return (me.full_name ?? "").trim();
  }, apiBase);
}

const identity = (page: Page) => page.locator("[data-workspace-topbar] [data-shell-identity]");

for (const { role, landing } of WORKSPACES) {
  test(`header names the signed-in ${role} from /auth/me`, async ({ page }) => {
    await page.setViewportSize({ width: 1366, height: 768 });
    await openWorkspace(page, role);
    const expected = await profileName(page);
    expect(expected.length, `/auth/me full_name for ${role}`).toBeGreaterThan(0);
    await page.goto(landing);
    await expect(identity(page)).toBeVisible();
    await expect(identity(page)).toHaveCSS("visibility", "visible");
    await expect(identity(page).locator("span[title]")).toHaveText(expected);
  });
}

test("the late name never moves the header controls", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await openWorkspace(page, "doctor");
  let release: () => void = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/api/auth/me", async (route) => {
    await held;
    await route.continue();
  });
  await page.goto("/dashboard/today");
  await expect(identity(page)).toBeVisible();
  // While no name is known the account menu still opens and offers sign-out.
  await identity(page).click();
  const signOut = page.locator("[data-leaves-page='true']");
  await expect(signOut).toBeVisible();
  await expect(signOut).toHaveRole("menuitem");
  await page.keyboard.press("Escape");
  await expect(signOut).toBeHidden();
  await expect(identity(page).locator("span[title]")).toHaveCount(0);
  const boxes = async () =>
    page.evaluate(() => {
      const header = document.querySelector("[data-workspace-topbar]")!;
      const controls = [...header.querySelectorAll<HTMLElement>(".ml-auto > :not([data-shell-identity])")];
      return controls.map((el) => { const r = el.getBoundingClientRect(); return [Math.round(r.x), Math.round(r.y), Math.round(r.width)]; });
    });
  const avatar = () => identity(page).evaluate((el) => { const r = el.getBoundingClientRect(); return [Math.round(r.x), Math.round(r.width)]; });
  const before = await boxes();
  const avatarBefore = await avatar();
  expect(before.length).toBeGreaterThanOrEqual(3);
  release();
  await expect(identity(page).locator("span[title]")).toHaveCount(1);
  expect(await boxes()).toEqual(before);
  expect(await avatar(), "the identity slot itself keeps its geometry").toEqual(avatarBefore);
});

test("a failed or mismatched profile read shows no name and keeps the workspace", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await openWorkspace(page, "doctor");
  for (const answer of ["error", "other-user"] as const) {
    await page.unroute("**/api/auth/me");
    await page.route("**/api/auth/me", (route) =>
      answer === "error"
        ? route.fulfill({ status: 500, contentType: "application/json", body: "{}" })
        : route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ id: 987654321, full_name: "Someone Else" }) }),
    );
    const meAnswered = page.waitForResponse("**/api/auth/me");
    await page.goto("/dashboard/today");
    await meAnswered;
    await expect(page.locator("[data-workspace-content]")).toBeAttached();
    await page.waitForTimeout(300);
    await expect(identity(page)).toBeVisible();
    await expect(identity(page).locator("span[title]")).toHaveCount(0);
    await expect(identity(page)).not.toContainText("Someone Else");
  }
});
