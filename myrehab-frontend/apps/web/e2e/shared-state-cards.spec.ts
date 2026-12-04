/**
 * Shared empty/error state contract (DS-003, REC-001, A11Y-001).
 *
 * `components/states` (role hubs) carried its own copy of the StateCard markup
 * from `uz/states.tsx`. Both now render through StateCard. This barrier drives
 * the REAL role hubs (signed in through the local Explore door) into their
 * failure and empty states at the API boundary and asserts what a user and a
 * screen reader get:
 *   error  — role="alert", a named heading, a working retry that re-requests;
 *   empty  — a named heading and a reason; role="status" only when it holds no action;
 * and records the rendered card signature (tag/class/text tree) so a build
 * before and after the consolidation can be compared for visual identity.
 */
import { mkdirSync, writeFileSync } from "node:fs";

import { expect, test, type Page } from "@playwright/test";
import { requireApiBase } from "./support/production-barrier";

const apiBase = requireApiBase();
const signatureDir = process.env.O5_STATE_SIGNATURES;

const HUBS = [
  { role: "caregiver", route: "/dashboard/caregiver-today", api: "**/api/caregivers/dashboard", empty: { patients: [] }, emptyHasAction: false },
  { role: "nurse", route: "/dashboard/nurse-today", api: "**/api/nurse-visits/**", empty: [], emptyHasAction: true },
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

async function signature(page: Page, selector: string) {
  return page.locator(selector).first().evaluate((root) => {
    const walk = (el: Element): unknown => ({
      tag: el.tagName.toLowerCase(),
      role: el.getAttribute("role"),
      cls: (el.getAttribute("class") ?? "").split(/\s+/).filter(Boolean).sort().join(" "),
      text: el.children.length ? undefined : (el.textContent ?? "").trim(),
      kids: [...el.children].filter((c) => c.tagName.toLowerCase() !== "svg").map(walk),
    });
    const rect = root.getBoundingClientRect();
    return { box: [Math.round(rect.width), Math.round(rect.height)], tree: walk(root) };
  });
}

function record(name: string, value: unknown) {
  if (!signatureDir) return;
  mkdirSync(signatureDir, { recursive: true });
  writeFileSync(`${signatureDir}/${name}.json`, JSON.stringify(value, null, 1));
}

for (const hub of HUBS) {
  test(`${hub.role} hub: failure is an announced, recoverable alert`, async ({ page }) => {
    await page.setViewportSize({ width: 1366, height: 768 });
    await openWorkspace(page, hub.role);
    let calls = 0;
    await page.route(hub.api, (route) => {
      calls += 1;
      return route.fulfill({ status: 500, contentType: "application/json", body: "{}" });
    });
    await page.goto(hub.route);
    const alert = page.locator("[data-workspace-content] [role='alert']").first();
    await expect(alert).toBeVisible();
    await expect(alert.getByRole("heading", { level: 2 })).not.toHaveText("");
    const retry = alert.getByRole("button", { name: /\S/ });
    await expect(retry).toBeVisible();
    const box = await retry.boundingBox();
    expect(box !== null && box.height >= 40 && box.width >= 40, "retry meets the 40px policy").toBe(true);
    record(`${hub.role}-error`, await signature(page, "[data-workspace-content] [role='alert']"));
    const before = calls;
    await retry.click();
    await expect.poll(() => calls).toBeGreaterThan(before);
  });

  test(`${hub.role} hub: no data is an empty state, not an error`, async ({ page }) => {
    await page.setViewportSize({ width: 1366, height: 768 });
    await openWorkspace(page, hub.role);
    await page.route(hub.api, (route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(hub.empty) }));
    await page.goto(hub.route);
    const content = page.locator("[data-workspace-content]");
    await expect(content.locator("[aria-busy='true']")).toHaveCount(0, { timeout: 15_000 });
    await expect(content.locator("[role='alert']")).toHaveCount(0);
    const empty = content.locator("[data-panel]:has(h2)").first();
    await expect(empty).toBeVisible();
    await expect(empty.getByRole("heading", { level: 2 })).not.toHaveText("");
    await expect(empty.locator("[data-state-description]").first()).not.toHaveText("");
    // A live region announces text; one hosting the next-action control would mix
    // an announcement with an interaction target, so only the text-only card is a status.
    if (hub.emptyHasAction) {
      await expect(empty).not.toHaveAttribute("role", /.+/);
      await expect(empty.getByRole("link", { name: /\S/ })).toBeVisible();
    } else {
      await expect(empty).toHaveAttribute("role", "status");
    }
    record(`${hub.role}-empty`, await signature(page, "[data-workspace-content] [data-panel]:has(h2)"));
  });
}
