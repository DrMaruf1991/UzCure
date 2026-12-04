/**
 * Tall-viewport evidence of the deployed plan screen (read-only). Sections taller than a
 * desktop viewport cannot be element-captured inside the pane scroller (Playwright falls back
 * to document coordinates), so this opens each job at 1440x2600 and screenshots the sections,
 * plus the pane scrolled by 600px to show the sticky strip and bar. Never edits or approves.
 */
import { expect, test, type BrowserContext } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const WEB = process.env.PLAYWRIGHT_BASE_URL ?? "";
const API = process.env.NEXT_PUBLIC_API_BASE_URL ?? "";
const OUT = join(process.env.CAPTURE_DIR ?? "test-results/ux-capture", "tall");
type Job = { lang: string; doctor: string; job: string };
const JOBS: Job[] = JSON.parse(process.env.CAPTURE_JOBS || "[]");
const SECTIONS = ["overview", "goals", "phases", "safety", "findings", "plan-decision"];

test.skip(!WEB.includes("staging.uzcure.com") || !API.includes("api-staging.uzcure.com"), "live staging only");
test.setTimeout(300_000);

async function signIn(context: BrowserContext, body: Record<string, string>) {
  const page = await context.newPage();
  await page.goto(`${WEB}/build.json`);
  const status = await page.evaluate(
    async ({ api, payload }) => (await fetch(`${api}/auth/workspace-access`, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) })).status,
    { api: API, payload: body },
  );
  await page.close();
  expect(status).toBe(200);
}

for (const { lang, job } of JOBS) {
  test(`tall evidence ${lang}`, async ({ browser }) => {
    const dir = join(OUT, lang);
    mkdirSync(dir, { recursive: true });
    const context = await browser.newContext({ viewport: { width: 1440, height: 2600 } });
    await context.addInitScript((value) => { try { localStorage.setItem("uzcure.lang", value); } catch { /* ignore */ } }, lang);
    await signIn(context, { role: "doctor" });
    const page = await context.newPage();
    await page.goto(`${WEB}/dashboard/composer?job_id=${job}`);
    await expect(page.locator("[data-plan-facts]")).toBeVisible({ timeout: 60_000 });
    await page.waitForLoadState("networkidle", { timeout: 30_000 }).catch(() => undefined);
    for (const id of SECTIONS) {
      const section = page.locator(`#${id}`);
      if (!(await section.count())) continue;
      await section.scrollIntoViewIfNeeded().catch(() => undefined);
      await section.screenshot({ path: join(dir, `${id}.png`) }).catch(() => undefined);
    }
    // section heads must never overflow their row (Cyrillic toolbars)
    const overflow = await page.locator("[data-section-head]").evaluateAll((nodes) => nodes.filter((n) => n.scrollWidth > n.clientWidth + 1).map((n) => `${n.getAttribute("data-section-head")} ${n.clientWidth}/${n.scrollWidth}`));
    expect(overflow, "section heads overflowing").toEqual([]);
    // the pane scrolled: sticky strip with the title, the bar at the foot
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.evaluate(() => { document.querySelector("[data-rehab-workflow]")?.scrollTo({ top: 700 }); });
    await page.waitForTimeout(400);
    await page.screenshot({ path: join(dir, "scrolled-700.png") });
    await context.close();
  });
}
