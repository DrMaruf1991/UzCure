/**
 * LIVE UX capture of the generated-plan review screen (real Google Chrome, deployed staging, no mocks).
 *
 * For each plan job (CAPTURE_JOBS='[{"lang":"en","doctor":"en","job":"<id>"}, ...]') and each
 * desktop viewport project it writes to $CAPTURE_DIR/<lang>/<project>/:
 *   - section-<n>-<id>.png : every plan section as rendered (element screenshots)
 *   - viewport-top.png     : the first screen as the doctor sees it
 *   - metrics.json         : axe violations (WCAG 2.2 AA), cumulative layout shift, long tasks,
 *                            console errors, 4xx/5xx, horizontal overflow, clipped/truncated text,
 *                            scroll containers, type scale (sizes/weights/line-heights in use),
 *                            nested bordered cards, controls per section (Add/Edit/Delete).
 * Read-only: it opens existing plans and never edits, approves or generates.
 */
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type BrowserContext } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import type { PlanCondition } from "../src/lib/plan-condition";
import { join } from "node:path";

const WEB = process.env.PLAYWRIGHT_BASE_URL ?? "";
const API = process.env.NEXT_PUBLIC_API_BASE_URL ?? "";
const OUT = process.env.CAPTURE_DIR ?? "test-results/ux-capture";
type Job = { lang: string; doctor: string; job: string };
const JOBS: Job[] = JSON.parse(process.env.CAPTURE_JOBS || "[]");
/* CAPTURE_SINCE=<ISO time>: capture every job the doctor account generated
   since then, in the language each was generated in (freshly generated plans,
   never historical screenshots). The ids come from the job list at run time. */
const SINCE = process.env.CAPTURE_SINCE ?? "";
const SINCE_DOCTOR = process.env.CAPTURE_DOCTOR ?? "en";

test.skip(!WEB.includes("staging.uzcure.com") || !API.includes("api-staging.uzcure.com"), "live staging only");
test.setTimeout(300_000);

async function signIn(context: BrowserContext, body: Record<string, string>) {
  const page = await context.newPage();
  await page.goto(`${WEB}/build.json`);
  const status = await page.evaluate(
    async ({ api, payload }) =>
      (await fetch(`${api}/auth/workspace-access`, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) })).status,
    { api: API, payload: body },
  );
  await page.close();
  expect(status).toBe(200);
}

if (SINCE) {
  test("capture every plan generated since CAPTURE_SINCE", async ({ browser }, info) => {
    test.setTimeout(1_800_000);
    const listContext = await browser.newContext();
    await signIn(listContext, { role: "doctor" });
    const listPage = await listContext.newPage();
    await listPage.goto(`${WEB}/build.json`);
    const rows = await listPage.evaluate(async ({ api }) => {
      const body = await (await fetch(`${api}/plans/jobs?status=succeeded&limit=50`, { credentials: "include" })).json();
      const list = Array.isArray(body) ? body : body.items || body.jobs || body.data || [];
      return list as Array<{ job_id: string; created_at: string; patient_id: number }>;
    }, { api: API });
    const fresh = rows.filter((r) => r.created_at >= SINCE);
    const langs = await listPage.evaluate(async ({ api, ids }) => {
      const out: Record<string, string> = {};
      for (const id of ids) {
        const j = await (await fetch(`${api}/plans/jobs/${id}`, { credentials: "include" })).json();
        out[id] = String(j.output_language || j.result?.output_language || "en");
      }
      return out;
    }, { api: API, ids: fresh.map((r) => r.job_id) });
    await listContext.close();
    mkdirSync(OUT, { recursive: true });
    writeFileSync(join(OUT, `jobs-${info.project.name}.json`), JSON.stringify(fresh.map((r) => ({ ...r, lang: langs[r.job_id] })), null, 1));
    expect(fresh.length).toBeGreaterThan(0);
    const results = [];
    for (const r of fresh) results.push(await captureOne(browser, info, langs[r.job_id], SINCE_DOCTOR, r.job_id, `${r.patient_id}-${r.created_at.slice(11, 16).replace(":", "")}`));
    expectNoLoss(results);
  });
}

for (const { lang, doctor, job } of JOBS) {
  test(`capture plan review ${lang} ${job.slice(0, 8)}`, async ({ browser }, info) => {
    expectNoLoss([await captureOne(browser, info, lang, doctor, job, job.slice(0, 8))]);
  });
}

/* The UI language follows the plan language: uz-cyrl plans are read in the
   uz-Cyrl interface, and so on. */
const UI_LANG: Record<string, string> = { en: "en", ru: "ru", uz: "uz", "uz-cyrl": "uz-Cyrl", "uz-Cyrl": "uz-Cyrl" };

async function captureOne(
  browser: import("@playwright/test").Browser,
  info: import("@playwright/test").TestInfo,
  planLang: string,
  doctor: string,
  job: string,
  tag: string,
) {
  const lang = UI_LANG[planLang] ?? planLang;
  {
    const dir = join(OUT, `${lang}-${tag}`, info.project.name);
    mkdirSync(dir, { recursive: true });
    const context = await browser.newContext();
    await context.addInitScript((value) => {
      try { localStorage.setItem("uzcure.lang", value); } catch { /* ignore */ }
      (window as unknown as { __cls: number; __long: number[] }).__cls = 0;
      (window as unknown as { __cls: number; __long: number[] }).__long = [];
      try {
        new PerformanceObserver((list) => {
          for (const entry of list.getEntries() as unknown as Array<{ hadRecentInput: boolean; value: number }>) {
            if (!entry.hadRecentInput) (window as unknown as { __cls: number }).__cls += entry.value;
          }
        }).observe({ type: "layout-shift", buffered: true });
        new PerformanceObserver((list) => {
          for (const entry of list.getEntries()) (window as unknown as { __long: number[] }).__long.push(Math.round(entry.duration));
        }).observe({ type: "longtask", buffered: true });
      } catch { /* observers unsupported */ }
    }, lang);
    await signIn(context, { role: "doctor" });
    const page = await context.newPage();
    const consoleErrors: string[] = [];
    const http: string[] = [];
    page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text().slice(0, 240)); });
    page.on("response", (r) => { if (r.status() >= 400 && (r.url().startsWith(API) || r.url().startsWith(WEB))) http.push(`${r.status()} ${r.url().replace(API, "API").split("?")[0]}`); });
    const t0 = Date.now();
    await page.goto(`${WEB}/dashboard/composer?job_id=${job}`);
    await expect(page.locator("[data-plan-facts]")).toBeVisible({ timeout: 60_000 });
    const renderMs = Date.now() - t0;
    await page.waitForLoadState("networkidle", { timeout: 30_000 }).catch(() => undefined);
    await page.waitForTimeout(1500);
    await page.screenshot({ path: join(dir, "viewport-top.png") });

    /* WHAT THE DOCTOR SEES, SCREEN BY SCREEN. The plan scrolls inside its own
       panel, so element screenshots of sections below that panel's fold are
       blank; step the panel instead and capture each screen. */
    const steps = await page.evaluate(() => {
      const all = Array.from(document.querySelectorAll<HTMLElement>("main *"));
      const scroller = all
        .filter((e) => /(auto|scroll)/.test(getComputedStyle(e).overflowY) && e.scrollHeight > e.clientHeight + 40)
        .sort((a, b) => b.scrollHeight - a.scrollHeight)[0];
      if (!scroller) return 0;
      scroller.setAttribute("data-capture-scroller", "");
      return Math.min(40, Math.ceil(scroller.scrollHeight / Math.max(200, scroller.clientHeight - 60)));
    });
    for (let step = 0; step < steps; step++) {
      await page.evaluate((index) => {
        const el = document.querySelector<HTMLElement>("[data-capture-scroller]");
        if (el) el.scrollTop = index * Math.max(200, el.clientHeight - 60);
      }, step);
      await page.waitForTimeout(250);
      await page.screenshot({ path: join(dir, `screen-${String(step).padStart(2, "0")}.png`) });
    }

    const sections = page.locator("[data-plan-section]");
    const count = await sections.count();
    const sectionIds: string[] = [];
    for (let i = 0; i < count; i++) {
      const section = sections.nth(i);
      const id = ((await section.getAttribute("id")) || (await section.getAttribute("aria-labelledby")) || `s${i}`).replace(/[^a-z0-9_-]+/gi, "_").slice(0, 40);
      sectionIds.push(id);
      if (!(await section.isVisible())) continue;
      await section.scrollIntoViewIfNeeded().catch(() => undefined);
      await section.screenshot({ path: join(dir, `section-${String(i).padStart(2, "0")}-${id}.png`) }).catch(() => undefined);
    }

    const dom = await page.evaluate(() => {
      const els = Array.from(document.querySelectorAll<HTMLElement>("main *"));
      const px = (v: string) => Math.round(parseFloat(v) * 10) / 10;
      const sizes: Record<string, number> = {};
      const weights: Record<string, number> = {};
      const lineHeights: Record<string, number> = {};
      const clipped: string[] = [];
      const truncated: string[] = [];
      const scrollers: string[] = [];
      let nestedCards = 0;
      const isCard = (e: Element) => {
        const s = getComputedStyle(e);
        return parseFloat(s.borderTopWidth) > 0 && parseFloat(s.borderTopLeftRadius) >= 6;
      };
      const label = (e: HTMLElement) => `${e.tagName.toLowerCase()}${e.id ? "#" + e.id : ""}.${String(e.className).split(" ").slice(0, 3).join(".")}`.slice(0, 90);
      for (const e of els) {
        const s = getComputedStyle(e);
        const hasText = Array.from(e.childNodes).some((n) => n.nodeType === 3 && (n.textContent || "").trim().length > 1);
        if (hasText) {
          sizes[px(s.fontSize)] = (sizes[px(s.fontSize)] || 0) + 1;
          weights[s.fontWeight] = (weights[s.fontWeight] || 0) + 1;
          const lh = s.lineHeight === "normal" ? "normal" : String(Math.round((parseFloat(s.lineHeight) / parseFloat(s.fontSize)) * 100) / 100);
          lineHeights[lh] = (lineHeights[lh] || 0) + 1;
          if (s.textOverflow === "ellipsis" && e.scrollWidth > e.clientWidth + 1) truncated.push(`${label(e)} :: ${(e.textContent || "").trim().slice(0, 60)}`);
        }
        if (/(hidden|clip)/.test(s.overflowX) && e.scrollWidth > e.clientWidth + 2 && e.clientWidth > 0 && hasText) clipped.push(`${label(e)} ${e.clientWidth}/${e.scrollWidth}`);
        if (/(auto|scroll)/.test(s.overflowY) && e.scrollHeight > e.clientHeight + 20) scrollers.push(`${label(e)} ${e.clientHeight}/${e.scrollHeight}`);
        if (isCard(e) && e.parentElement?.closest("*") && (() => { let p: HTMLElement | null = e.parentElement; let depth = 0; while (p && p.tagName !== "MAIN") { if (isCard(p)) depth++; p = p.parentElement; } return depth >= 2; })()) nestedCards++;
      }
      const media = Array.from(document.querySelectorAll("main [data-exercise-row], main [data-row]")).slice(0, 40).map((row) => (row.textContent || "").replace(/\s+/g, " ").match(/(Watch demonstration|No demonstration available|Add video|Video not required|Accept without video)/gi)?.join("|") || "").filter(Boolean);
      return {
        overflowX: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        docHeight: document.documentElement.scrollHeight,
        htmlLang: document.documentElement.lang,
        fontSizes: sizes,
        fontWeights: weights,
        lineHeights,
        clipped: clipped.slice(0, 40),
        truncated: truncated.slice(0, 40),
        scrollContainers: scrollers.slice(0, 20),
        nestedCardsDepth3: nestedCards,
        media,
      };
    });
    /* Each plan section's add / edit / remove controls, by role and accessible
       name from the accessibility tree (never by tag): what a doctor can do there. */
    const ADD = /^(\+\s*)?(add|добав|qo.?sh|қўш)/i;
    const EDIT = /(edit|измен|редакт|tahrir|таҳрир|o.?zgart|ўзгарт)/i;
    const REMOVE = /(delete|remove|удал|o.?chir|ўчир)/i;
    const controls: Array<{ section: string; add: number; edit: number; remove: number }> = [];
    for (let i = 0; i < count; i++) {
      const section = sections.nth(i);
      const tree = await section.ariaSnapshot().catch(() => "");
      const names = [...tree.matchAll(/- button "([^"]*)"/g)].map((match) => match[1]);
      controls.push({
        section: (await section.getAttribute("data-plan-section")) ?? `s${i}`,
        add: names.filter((name) => ADD.test(name)).length,
        edit: names.filter((name) => EDIT.test(name)).length,
        remove: names.filter((name) => REMOVE.test(name)).length,
      });
    }
    const axe = await new AxeBuilder({ page }).include("main").withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
    /* THE SCREEN'S OWN STATEMENT OF ITS CONDITION (lib/plan-condition.ts),
       with every section opened so the statement is complete. Recorded, and
       asserted after the context closes: a live plan whose content does not
       reach the screen fails the capture by its payload paths. */
    await page.locator("[data-expand-all]").click();
    const readCondition = async () => JSON.parse((await page.getByTestId("plan-workspace").getAttribute("data-plan-condition")) ?? "null") as PlanCondition | null;
    await expect.poll(async () => (await readCondition())?.folded ?? ["unstated"], { timeout: 15_000 }).toEqual([]);
    await expect.poll(async () => (await readCondition())?.lost.length ?? -1, { timeout: 15_000 }).toBe(0).catch(() => undefined);
    const condition = await readCondition();
    const perf = await page.evaluate(() => ({ cls: (window as unknown as { __cls: number }).__cls, longTasks: (window as unknown as { __long: number[] }).__long }));
    writeFileSync(join(dir, "metrics.json"), JSON.stringify({
      job, lang, project: info.project.name, viewport: page.viewportSize(), renderMs, sectionIds,
      cls: Math.round(perf.cls * 1000) / 1000, longTasks: perf.longTasks.length, longTaskMsTotal: perf.longTasks.reduce((a, b) => a + b, 0), longestTaskMs: Math.max(0, ...perf.longTasks),
      consoleErrors, http, condition, controls,
      axe: axe.violations.map((v) => ({ id: v.id, impact: v.impact, help: v.help, nodes: v.nodes.length, sample: v.nodes.slice(0, 3).map((n) => n.target.join(" ")) })),
      ...dom,
    }, null, 1));
    await context.close();
    return { job, lang, project: info.project.name, stated: condition !== null, lost: condition?.lost ?? [] };
  }
}

/* Every plan is captured first; the screens' statements are asserted
   together, so one plan's loss never hides the next plan's. */
function expectNoLoss(results: Array<Awaited<ReturnType<typeof captureOne>>>) {
  const report = results.filter((r) => !r.stated || r.lost.length);
  expect(report, JSON.stringify(report, null, 1)).toEqual([]);
}
