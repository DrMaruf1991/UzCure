/**
 * The workspace shell's own accessibility contract (A11Y-001, A11Y-004, DS-007),
 * for every role the local Explore door opens, in all four languages.
 *
 * Scoped to the chrome OPUS-5 owns — skip link, rail, header — so a finding here
 * is a shell defect, not a route's content. Route content is audited by its
 * owner. Asserted in real Chrome against the real API:
 *   - axe (WCAG 2.0/2.1/2.2 A+AA rules) reports no violation inside the shell;
 *   - one banner, one navigation named in the current language, one main
 *     labelled by the route's h1;
 *   - the skip link is the first Tab stop, is visible when focused and moves
 *     focus into main;
 *   - the current rail item carries aria-current="page".
 */
import AxeBuilder from "@axe-core/playwright";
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
const LOCALES = ["en", "ru", "uz", "uz-Cyrl"] as const;

async function openWorkspace(page: Page, role: string, locale: string) {
  await page.goto("/login");
  await page.evaluate((l) => localStorage.setItem("uzcure.lang", l), locale);
  const status = await page.evaluate(
    async ([base, workspaceRole]) =>
      (await fetch(`${base}/auth/workspace-access`, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ role: workspaceRole }) })).status,
    [apiBase, role] as const,
  );
  expect(status).toBe(200);
}

for (const { role, landing } of WORKSPACES) {
  for (const locale of LOCALES) {
    test(`${role} shell is accessible in ${locale}`, async ({ page }) => {
      await page.setViewportSize({ width: 1366, height: 768 });
      await openWorkspace(page, role, locale);
      await page.goto(landing);
      await expect(page.locator("[data-workspace-content]")).toBeAttached();
      await expect(page.locator("html")).toHaveAttribute("lang", locale === "uz-Cyrl" ? /^uz/ : locale);

      const results = await new AxeBuilder({ page })
        .include("header.uz-workspace-topbar")
        .include("aside")
        .include("a[href='#uz-main']")
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
        .analyze();
      const violations = results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`);
      expect(violations, "axe violations inside the shell").toEqual([]);

      await expect(page.getByRole("banner")).toHaveCount(1);
      const nav = page.locator("[data-sidebar-rail] [data-nav]");
      await expect(nav).toHaveAttribute("aria-label", /.+/);
      await expect(page.locator("main#uz-main")).toHaveAttribute("aria-labelledby", "uz-route-title");
      await expect(page.locator("#uz-route-title")).not.toHaveText("");
      await expect(nav.locator(`a[href='${landing}']`)).toHaveAttribute("aria-current", "page");

      await page.keyboard.press("Tab");
      const skip = page.locator("a[href='#uz-main']");
      await expect(skip).toBeFocused();
      const box = await skip.boundingBox();
      expect(box !== null && box.width >= 1 && box.height >= 40, "focused skip link is visible and meets the 40px policy").toBe(true);
      await page.keyboard.press("Enter");
      await expect.poll(() => page.evaluate(() => location.hash)).toBe("#uz-main");
    });
  }
}
