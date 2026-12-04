import { expect, test, type Page } from "@playwright/test";
import { routeManifest, type ManifestRole } from "../src/lib/route-manifest";
import { workspaceStorageState } from "./support/workspace-session";

/**
 * Authenticated interactive-target floor (audit F10-1).
 *
 * route-sweep.spec.ts enforces a 40px minimum on interactive targets but never
 * authenticates, so it measures signed-out gate states only; a 143x20 video
 * link once shipped on /dashboard/patient-plan precisely because of that gap.
 * This spec applies the same rule to the signed-in doctor and patient
 * workspaces (the two clinical daily-driver roles). The measurement mirrors
 * route-sweep exactly so the product has one target-size standard, not two.
 */
const apiBase = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api").replace(/\/$/, "");
const ROLES: ManifestRole[] = ["doctor", "patient"];

async function authorize(page: Page, role: ManifestRole) {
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

for (const role of ROLES) {
  test(`${role}: every interactive target meets the 40px floor on all routes`, async ({ page }) => {
    test.setTimeout(240_000);
    await authorize(page, role);
    const offendersByRoute: Record<string, string[]> = {};
    for (const route of [...new Set(routeManifest[role])].map((r) => `/dashboard/${r}`)) {
      await page.goto(route, { waitUntil: "domcontentloaded" });
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      // Data-heavy clinical routes legitimately stay busy past the strict 5s
      // local default; measure geometry only on the settled page (mirrors the
      // route audit's aria-busy patience).
      await expect(page.locator('[aria-busy="true"]')).toHaveCount(0, { timeout: 15_000 });
      const offenders = await page
        .locator('a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[role="button"]')
        .evaluateAll((elements) =>
          elements.flatMap((element) => {
            const rect = element.getBoundingClientRect();
            const style = getComputedStyle(element);
            const visible =
              style.visibility !== "hidden" &&
              style.display !== "none" &&
              style.clipPath !== "inset(50%)" &&
              rect.width > 0 &&
              rect.height > 0;
            if (!visible || (rect.width >= 40 && rect.height >= 40)) return [];
            const text = (element.textContent ?? "").trim().slice(0, 40);
            const cls = typeof element.className === "string" ? element.className.split(/\s+/).slice(0, 3).join(".") : "";
            return [`${element.tagName.toLowerCase()}[${cls}] "${text}" ${Math.round(rect.width)}x${Math.round(rect.height)}`];
          }),
        );
      if (offenders.length) offendersByRoute[route] = offenders;
    }
    expect(offendersByRoute, `undersized interactive targets for ${role}`).toEqual({});
  });
}
