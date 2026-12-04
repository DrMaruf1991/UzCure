import { expect, test, type Page } from "@playwright/test";
import { requireApiBase } from "./support/production-barrier";

import { workspaceContext } from "./support/workspace-session";

const apiBase = requireApiBase();
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

/**
 * PAGE-043 — Patient Family access shows the server's status and scope, and
 * lets the patient change scope and revoke.
 *
 * THE DEFECT. The page counted every caregiver link as "Active" ("Active 1"
 * beside an "Invitation pending" card for the seeded caregiver), printed the raw
 * relation enum ("family") in every language, and offered no view of what a
 * supporter may see and no way to remove them. The authoritative contract is
 * GET/PATCH/DELETE /patient/family-access.
 *
 * READ test: any signed-in patient; counts and badges must equal the API's
 * `status` values. WRITE test (UZCURE_FLOW_WRITES=1): the credentialed
 * synthetic patient creates its own "O1 FAMILY" invite through the API, then
 * changes one permission and revokes it through the page. It never touches
 * another agent's links.
 */
type Screen = { members: Array<{ id: number; name: string; relation: string | null; status: "active" | "pending"; permissions: Record<string, boolean> }>; permission_keys: string[] };

async function readScreen(page: Page): Promise<Screen> {
  return page.evaluate(async (base) => (await fetch(`${base}/patient/family-access`, { credentials: "include" })).json(), apiBase);
}

test.describe("patient family access", () => {
  for (const lang of ["en", "ru"] as const) {
    test(`counts and badges are the server's statuses (${lang})`, async ({ browser }) => {
      const context = await workspaceContext(browser, "patient", apiBase, basePath, lang);
      try {
        const page = await context.newPage();
        await page.goto(`${basePath}/dashboard/patient-family`, { waitUntil: "domcontentloaded" });
        await expect(page.locator("main [aria-busy='true']")).toHaveCount(0, { timeout: 20_000 });
        const screen = await readScreen(page);
        test.skip(screen.members.length === 0, "this patient has no family links to compare");
        const active = screen.members.filter((m) => m.status === "active").length;
        const pending = screen.members.length - active;
        const counts = page.locator("main [data-family-counts] [data-uz-metric-value]");
        await expect(counts.nth(0)).toHaveText(String(active));
        await expect(counts.nth(1)).toHaveText(String(pending));
        for (const member of screen.members) {
          const card = page.locator(`main [data-member-id="${member.id}"]`);
          await expect(card).toHaveCount(1);
          for (const key of screen.permission_keys) {
            // One checkbox per server permission, in the server's state.
            const box = card.locator('input[type="checkbox"]').nth(screen.permission_keys.indexOf(key));
            if (member.permissions[key]) await expect(box).toBeChecked();
            else await expect(box).not.toBeChecked();
          }
          if (lang === "ru" && member.relation === "family") await expect(card).not.toContainText(/\bfamily\b/);
        }
      } finally {
        await context.close();
      }
    });
  }

  test("write: change one permission and revoke through the page (O1 synthetic patient)", async ({ browser }) => {
    test.skip(process.env.UZCURE_FLOW_WRITES !== "1", "writes family-access records: needs UZCURE_FLOW_WRITES=1 and a credentialed synthetic patient");
    const context = await workspaceContext(browser, "patient", apiBase, basePath, "en");
    try {
      const page = await context.newPage();
      await page.goto(`${basePath}/dashboard/patient-family`, { waitUntil: "domcontentloaded" });
      const name = `O1 FAMILY ${Date.now()} Nodira Abdurakhmonova-Yusupova`;
      const created = await page.evaluate(async ({ base, name }) => {
        const csrf = document.cookie.split("; ").find((c) => c.startsWith("mr_csrf="))?.slice(8);
        const response = await fetch(`${base}/patient/family-access`, {
          method: "POST",
          credentials: "include",
          headers: { "Content-Type": "application/json", ...(csrf ? { "X-CSRF-Token": decodeURIComponent(csrf) } : {}) },
          body: JSON.stringify({ name, relation: "sibling" }),
        });
        return { status: response.status, body: await response.json() };
      }, { base: apiBase, name });
      expect(created.status).toBe(201);
      const id = created.body.member.id as number;

      await page.reload({ waitUntil: "domcontentloaded" });
      const card = page.locator(`main [data-member-id="${id}"]`);
      await expect(card).toContainText("Pending", { timeout: 20_000 });
      await expect(card).toContainText("Brother or sister");
      const labs = card.getByRole("checkbox", { name: "Laboratory results" });
      await expect(labs).not.toBeChecked();

      const patch = page.waitForResponse((r) => r.request().method() === "PATCH" && r.url().endsWith(`/patient/family-access/${id}`));
      // The box follows the server's answer, not the click (no optimistic grant).
      // The row label is the 40px target; the native checkbox is visually hidden.
      await card.locator("[data-choice-row]").filter({ hasText: "Laboratory results" }).click();
      expect((await patch).status()).toBe(200);
      await expect(labs).toBeChecked();
      await page.reload({ waitUntil: "domcontentloaded" });
      await expect(page.locator(`main [data-member-id="${id}"]`).getByRole("checkbox", { name: "Laboratory results" })).toBeChecked({ timeout: 20_000 });
      expect((await readScreen(page)).members.find((m) => m.id === id)?.permissions.labs).toBe(true);

      await page.locator(`main [data-member-id="${id}"]`).getByRole("button", { name: "Remove access" }).click();
      const dialog = page.getByRole("dialog");
      await expect(dialog).toContainText(name);
      const removal = page.waitForResponse((r) => r.request().method() === "DELETE" && r.url().endsWith(`/patient/family-access/${id}`));
      await dialog.getByRole("button", { name: "Remove access" }).click();
      expect((await removal).status()).toBe(200);
      await expect(page.locator(`main [data-member-id="${id}"]`)).toHaveCount(0);
      await page.reload({ waitUntil: "domcontentloaded" });
      await expect(page.locator(`main [data-member-id="${id}"]`)).toHaveCount(0);
      expect((await readScreen(page)).members.some((m) => m.id === id)).toBe(false);
    } finally {
      await context.close();
    }
  });
});
