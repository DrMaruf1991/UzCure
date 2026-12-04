/**
 * Recurrence barrier: Back after a reload shows the page its URL names
 * (NAV-107, FLOW-016; OPUS-3 request opus5-o3-back-after-reload-desync).
 *
 * Root: after a reload, Back to an earlier entry of the same document is a
 * same-document popstate. Landing before hydration, no router listener handled
 * it — the URL moved, the reloaded page stayed (11/16 on db41da05 when popstate
 * preceded pageshow). HistoryHydrationSync (root layout) now re-renders the live
 * URL on mount.
 *
 * Deterministic: the app's JS chunks are held back after the reload, so Back
 * lands before hydration on every run. The test also asserts the event order it
 * relies on (popstate before pageshow), so it cannot pass by timing luck.
 * Real Chrome, real API (local Explore door), two workspaces.
 */
import { expect, test, type Page } from "@playwright/test";

import { requireApiBase } from "./support/production-barrier";

const apiBase = requireApiBase();

const CASES = [
  { role: "nurse", start: "/dashboard/nurse", next: "/dashboard/nurse-today" },
  { role: "doctor", start: "/dashboard/today", next: "/dashboard/patients" },
] as const;

async function openWorkspace(page: Page, role: string) {
  await page.goto("/login");
  const status = await page.evaluate(
    async ([base, workspaceRole]) =>
      (await fetch(`${base}/auth/workspace-access`, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ role: workspaceRole }) })).status,
    [apiBase, role] as const,
  );
  expect(status).toBe(200);
}

const title = (page: Page) => page.locator("#uz-route-title");

for (const { role, start, next } of CASES) {
  test(`${role}: Back after reload, before hydration, renders the route the URL names`, async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.addInitScript(() => {
      const log: string[] = [];
      (window as unknown as { __o5History: string[] }).__o5History = log;
      addEventListener("popstate", () => log.push(`popstate ${location.pathname}`));
      addEventListener("pageshow", () => log.push(`pageshow ${location.pathname}`));
    });
    await openWorkspace(page, role);

    await page.goto(start, { waitUntil: "networkidle" });
    await expect(page.locator("[data-workspace-content]")).toBeAttached();
    const startTitle = (await title(page).innerText()).trim();
    await page.locator(`[data-sidebar-rail] [data-nav-link][href='${next}']`).click();
    await expect(page).toHaveURL((url) => url.pathname === next);
    await expect(title(page)).not.toHaveText(startTitle);
    const nextTitle = (await title(page).innerText()).trim();

    // Hold the bundles so the reloaded document cannot hydrate before Back.
    let release: () => void = () => {};
    const held = new Promise<void>((resolve) => { release = resolve; });
    await page.route("**/_next/static/chunks/**", async (route) => { await held; await route.continue().catch(() => {}); });
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.goBack({ waitUntil: "commit" });
    expect(new URL(page.url()).pathname).toBe(start);
    release();
    await page.unroute("**/_next/static/chunks/**");

    await expect(page.locator("[data-workspace-content]")).toBeAttached({ timeout: 20_000 });
    const order = await page.evaluate(() => (window as unknown as { __o5History: string[] }).__o5History.join(" | "));
    expect(order, "Back landed before hydration (popstate before pageshow)").toMatch(new RegExp(`^popstate ${start.replace(/\//g, "\\/")}`));

    await expect(page).toHaveURL((url) => url.pathname === start);
    await expect(title(page), "the page matches the URL").toHaveText(startTitle, { timeout: 15_000 });
    await expect(title(page)).not.toHaveText(nextTitle);
    await expect(page.locator(`[data-sidebar-rail] [data-nav-link][href='${start}']`)).toHaveAttribute("aria-current", "page");

    // History still works in both directions afterwards.
    await page.goForward();
    await expect(page).toHaveURL((url) => url.pathname === next);
    await expect(title(page)).toHaveText(nextTitle, { timeout: 15_000 });
  });
}
