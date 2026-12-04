/**
 * CPU profile of the deployed plan screen's load (read-only, real Chrome, CDP Profiler).
 * Writes $CAPTURE_DIR/profile/<lang>-<project>.json with the long tasks and the top
 * functions by self time, so a long task is attributed to code, not guessed at.
 */
import { expect, test, type BrowserContext } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const WEB = process.env.PLAYWRIGHT_BASE_URL ?? "";
const API = process.env.NEXT_PUBLIC_API_BASE_URL ?? "";
const OUT = join(process.env.CAPTURE_DIR ?? "test-results/ux-capture", "profile");
type Job = { lang: string; doctor: string; job: string };
const JOBS: Job[] = JSON.parse(process.env.CAPTURE_JOBS || "[]");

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

type ProfileNode = { id: number; callFrame: { functionName: string; url: string; lineNumber: number }; children?: number[] };
type Profile = { nodes: ProfileNode[]; samples: number[]; timeDeltas: number[] };

for (const { lang, job } of JOBS) {
  test(`cpu profile ${lang}`, async ({ browser }, info) => {
    mkdirSync(OUT, { recursive: true });
    const context = await browser.newContext();
    await context.addInitScript((value) => {
      try { localStorage.setItem("uzcure.lang", value); } catch { /* ignore */ }
      (window as unknown as { __long: Array<{ start: number; duration: number }> }).__long = [];
      try {
        new PerformanceObserver((list) => {
          for (const entry of list.getEntries()) (window as unknown as { __long: Array<{ start: number; duration: number }> }).__long.push({ start: Math.round(entry.startTime), duration: Math.round(entry.duration) });
        }).observe({ type: "longtask", buffered: true });
      } catch { /* unsupported */ }
    }, lang);
    await signIn(context, { role: "doctor" });
    const page = await context.newPage();
    const cdp = await context.newCDPSession(page);
    await cdp.send("Profiler.enable");
    await cdp.send("Profiler.setSamplingInterval", { interval: 250 });
    await cdp.send("Profiler.start");
    await page.goto(`${WEB}/dashboard/composer?job_id=${job}`);
    await expect(page.locator("[data-plan-facts]")).toBeVisible({ timeout: 60_000 });
    await page.waitForLoadState("networkidle", { timeout: 30_000 }).catch(() => undefined);
    await page.waitForTimeout(1500);
    const { profile } = (await cdp.send("Profiler.stop")) as { profile: Profile };
    const longTasks = await page.evaluate(() => (window as unknown as { __long: unknown[] }).__long);
    const paint = await page.evaluate(() => performance.getEntriesByType("paint").map((e) => ({ name: e.name, at: Math.round(e.startTime) })));

    // self time per function: each sample charges its leaf node
    const byId = new Map(profile.nodes.map((n) => [n.id, n]));
    const self = new Map<string, { self: number; fn: string; url: string; line: number }>();
    profile.samples.forEach((id, i) => {
      const node = byId.get(id);
      if (!node) return;
      const key = `${node.callFrame.functionName || "(anonymous)"}@${node.callFrame.url.split("/").pop() || "(native)"}:${node.callFrame.lineNumber}`;
      const row = self.get(key) ?? { self: 0, fn: node.callFrame.functionName || "(anonymous)", url: node.callFrame.url, line: node.callFrame.lineNumber };
      row.self += profile.timeDeltas[i] ?? 0;
      self.set(key, row);
    });
    const top = [...self.values()].sort((a, b) => b.self - a.self).slice(0, 25).map((r) => ({ ...r, selfMs: Math.round(r.self / 100) / 10 }));
    // total by script url
    const byUrl = new Map<string, number>();
    for (const r of self.values()) byUrl.set(r.url.split("/").pop() || "(native)", (byUrl.get(r.url.split("/").pop() || "(native)") ?? 0) + r.self);
    const scripts = [...byUrl.entries()].sort((a, b) => b[1] - a[1]).slice(0, 12).map(([url, us]) => ({ url, ms: Math.round(us / 1000) }));
    writeFileSync(join(OUT, `${lang}-${info.project.name}.json`), JSON.stringify({ job, lang, paint, longTasks, top, scripts }, null, 1));
    await context.close();
  });
}
