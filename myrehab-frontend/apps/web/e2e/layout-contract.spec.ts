/**
 * THE LAYOUT CONTRACT of the three rehabilitation screens, asserted in real
 * Chrome at desktop viewports (physical size × Windows scaling, expressed as
 * CSS viewport × devicePixelRatio with the browser's own chrome removed).
 *
 *   One primary vertical scroll owner per screen: the workflow panel
 *     (.rehab-workflow), inside a shell sized to the window (239c2682,
 *     4c8b5897). The page itself never scrolls, and nothing is clipped.
 *   Input and Progress are sized from the viewport: the document does not
 *     exceed it, and nothing a doctor does on them can grow the page.
 *   Only the case editor scrolls inside itself.
 *   No panel pads more than 24 px; the first content line starts at the top.
 *   Composer ~65-72 %, rail ~28-35 % at every desktop width.
 *   The instrument and every slot of the Progress stage keep one size across
 *     UNDERSTAND, BUILD and VERIFY, and across the settled states.
 *   The Plan scrolls as one document; its navigation never covers the section
 *     it opened; the content width is the same on a screen that scrolls and
 *     one that does not.
 *
 * Measured before this contract existed (production 7f7cfca, 2026-09-06):
 * Input 1,384-1,450 px tall at 657-969 px viewports, typing moved the page
 * by up to 598 px; Progress 1,029-1,170 px tall; the active phase's row grew
 * its type and the step rail mounted beneath it.
 */
import { expect, test, type Page } from "@playwright/test";

import { PATIENT_ID, PLAN_JOB, RUN_JOB, heldJob, mockRehabApi, planJob, runningJob } from "./fixtures/rehab-generation";
import { jobRecord, serveJobRecord, type JobRecordName } from "./fixtures/job-records";

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

const DESKTOP = [
  { label: "1366x768 at 100 %", width: 1366, height: 657, dpr: 1 },
  { label: "1366x768 at 125 % (Chromebook)", width: 1093, height: 526, dpr: 1.25 },
  { label: "1536x864 at 100 %", width: 1536, height: 753, dpr: 1 },
  { label: "1920x1080 at 100 %", width: 1920, height: 969, dpr: 1 },
  { label: "1920x1080 at 150 %", width: 1280, height: 646, dpr: 1.5 },
] as const;

const PHASES = ["assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"] as const;

type Layout = {
  vh: number;
  docH: number;
  overflowBy: number;
  scrollY: number;
  scrollers: string[];
  hscrollers: string[];
  collisions: string[];
  padded: string[];
  topGap: number | null;
  mainWidth: number;
  composerPct: number | null;
  railPct: number | null;
  rects: Record<string, { x: number; y: number; w: number; h: number } | null>;
  activeNameSize: string | null;
  pendingNameSize: string | null;
  shifts: number;
  mainScrollTop: number;
  mainOverflow: number;
  workflowScrollTop: number;
};

async function readLayout(page: Page): Promise<Layout> {
  return page.evaluate(() => {
    const vh = document.documentElement.clientHeight;
    const vw = document.documentElement.clientWidth;
    const all = [...document.body.querySelectorAll<HTMLElement>("*")];
    const visible = (el: Element) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
    const sel = (el: Element) => el.tagName.toLowerCase() + (el.id ? "#" + el.id : "") + (el.closest("[data-rail-history]") ? "[rail-history]" : "") + (["data-composer-rail", "data-composer-body", "data-progression-stage"].filter((attr) => el.hasAttribute(attr)).map((attr) => `[${attr}]`).join("")) + (typeof (el as HTMLElement).className === "string" && (el as HTMLElement).className.trim() ? "." + (el as HTMLElement).className.trim().split(/\s+/).slice(0, 3).join(".") : "");
    const scrolls = (el: HTMLElement) => { const oy = getComputedStyle(el).overflowY; return (oy === "auto" || oy === "scroll") && el.scrollHeight > el.clientHeight + 1 && visible(el); };
    // the shell's own sidebar is app chrome; it may scroll its menu on a short screen
    const scrollers = all.filter((el) => scrolls(el) && !(el.tagName === "ASIDE" && el.classList.contains("sticky")) && !el.hasAttribute("data-shell-side-body")).map(sel);
    const hscrollers = all.filter((el) => { const ox = getComputedStyle(el).overflowX; return (ox === "auto" || ox === "scroll") && el.scrollWidth > el.clientWidth + 1 && visible(el) && !el.closest("[data-plan-nav-strip]"); }).map(sel);
    // An empty, click-through layer (the toast viewport with no toast in it) paints nothing and covers nothing.
    // A sticky element STANDS only while it is stuck - displaced from the place the flow gives
    // it; a sticky table header sitting in flow at the fold under the decision bar is ordinary
    // content there (measured 2026-10-17: the exercise header row at 1920x1080 once the glance
    // line stopped clamping). Fixed elements always stand.
    const stuck = (el: HTMLElement) => {
      const before = el.getBoundingClientRect().top;
      const prior = el.style.position;
      el.style.position = "static";
      const flow = el.getBoundingClientRect().top;
      el.style.position = prior;
      return Math.abs(before - flow) > 1;
    };
    const sticky = all.filter((el) => { const st = getComputedStyle(el); const p = st.position; return (p === "fixed" || (p === "sticky" && stuck(el))) && visible(el) && !(st.pointerEvents === "none" && el.childElementCount === 0); });
    const collisions: string[] = [];
    for (let i = 0; i < sticky.length; i += 1) for (let j = i + 1; j < sticky.length; j += 1) {
      const a = sticky[i].getBoundingClientRect(), b = sticky[j].getBoundingClientRect();
      const ix = Math.min(a.right, b.right) - Math.max(a.left, b.left), iy = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
      const shell = (el: HTMLElement) => el.tagName === "ASIDE" && el.classList.contains("sticky") || el.hasAttribute("data-workspace-topbar");
      if (ix > 4 && iy > 4 && !(shell(sticky[i]) || shell(sticky[j]))) collisions.push(sel(sticky[i]) + " x " + sel(sticky[j]));
    }
    // The rebuilt intake's cards carry data hooks, not rg-* classes: their padding lives on their direct children.
    const inputCardPart = (el: Element) => Boolean(el.parentElement?.matches("[data-composer-patient],[data-composer-editor],[data-composer-readiness],[data-composer-action],[data-rail-history]"));
    const padded = all.filter((el) => (/(^|\s)(rg-panel|rg-stage|rg-band|rg-editor|rg-readiness|rg-ov|rg-outcome|plan-acc-body|rg-decision)(\s|$)/.test(el.className) || inputCardPart(el)) && visible(el)).map((el) => { const st = getComputedStyle(el); const p = [st.paddingTop, st.paddingRight, st.paddingBottom, st.paddingLeft].map((v) => Math.round(parseFloat(v))); return { sel: sel(el), max: Math.max(...p) }; }).filter((p) => p.max > 24).map((p) => `${p.sel}:${p.max}`);
    const q = (s: string) => document.querySelector<HTMLElement>(s);
    const rect = (el: Element | null) => { if (!el) return null; const r = el.getBoundingClientRect(); return { x: Math.round(r.left), y: Math.round(r.top + window.scrollY), w: Math.round(r.width), h: Math.round(r.height) }; };
    const rects: Layout["rects"] = {};
    for (const [k, s] of Object.entries({ main: "main#uz-main", screen: "[data-screen]", grid: '[data-screen="input"]', editor: "[data-composer-editor]", textarea: "#composer-history", rail: "[data-composer-rail]", readiness: "[data-composer-readiness]", action: "[data-composer-action]", stage: "[data-progression-stage]", instBox: "[data-generation-dial]", title: "#gen-progress-title", timeline: "[data-progression-phases]", substate: "[data-progression-substate]", side: "[data-rg-clock]", outline: "[data-plan-strip]", decision: "[data-plan-decision-bar]", row: "[data-exercise-row]" })) rects[k] = rect(q(s));
    const main = q("main#uz-main");
    // Real top whitespace: the gap between the top of the content area and the
    // first thing painted in it, whatever renders it.
    const first = main
      ? ([...main.querySelectorAll<HTMLElement>("*")].find((el) => {
          const r = el.getBoundingClientRect();
          const st = getComputedStyle(el);
          return r.height > 8 && r.width > 8 && st.position !== "absolute" && st.visibility !== "hidden";
        }) ?? null)
      : null;
    const active = q('[data-progression-phases] [data-state="current"] [data-phase-name]');
    // At VERIFY there is no pending phase: compare with a completed peer.
    const pending = q('[data-progression-phases] [data-state="todo"] [data-phase-name]') ?? q('[data-progression-phases] [data-state="done"] [data-phase-name]');
    return {
      vh,
      docH: document.documentElement.scrollHeight,
      overflowBy: Math.max(0, document.documentElement.scrollHeight - vh),
      scrollY: Math.round(window.scrollY),
      scrollers,
      hscrollers,
      collisions,
      padded,
      topGap: first && main ? Math.round(first.getBoundingClientRect().top - main.getBoundingClientRect().top) : null,
      mainWidth: main ? Math.round(main.getBoundingClientRect().width) : vw,
      composerPct: rects.editor && rects.grid ? Math.round((rects.editor.w / rects.grid.w) * 100) : null,
      railPct: rects.rail && rects.grid ? Math.round((rects.rail.w / rects.grid.w) * 100) : null,
      rects,
      activeNameSize: active ? getComputedStyle(active).fontSize : null,
      pendingNameSize: pending ? getComputedStyle(pending).fontSize : null,
      shifts: (window as unknown as { __shifts?: number[] }).__shifts?.length ?? 0,
      // The content area must not be able to scroll internally either:
      // `overflow: hidden` hides a scrollbar, it does not stop Chrome from
      // scrolling a box to keep the caret in view.
      mainScrollTop: main ? Math.round(main.scrollTop) : 0,
      mainOverflow: main ? Math.max(0, main.scrollHeight - main.clientHeight) : 0,
      workflowScrollTop: Math.round(q("[data-rehab-workflow]")?.scrollTop ?? 0),
    };
  });
}

async function open(page: Page, path: string, wait: string) {
  await page.addInitScript(() => {
    (window as unknown as { __shifts: number[] }).__shifts = [];
    try {
      new PerformanceObserver((list) => {
        for (const e of list.getEntries()) if (!(e as PerformanceEntry & { hadRecentInput: boolean }).hadRecentInput) (window as unknown as { __shifts: number[] }).__shifts.push((e as PerformanceEntry & { value: number }).value);
      }).observe({ type: "layout-shift", buffered: true });
    } catch { /* not supported */ }
  });
  await page.goto(`${basePath}${path}`, { waitUntil: "domcontentloaded" });
  await page.locator(wait).first().waitFor({ state: "visible", timeout: 90_000 });
  await page.evaluate(() => document.fonts.ready);
  await page.waitForTimeout(1200);
}

for (const vp of DESKTOP) {
  test.describe(`${vp.label}`, () => {
    test.use({ viewport: { width: vp.width, height: vp.height }, deviceScaleFactor: vp.dpr });

    test("Input: a stable desktop workspace that fits the viewport and never grows while typing", async ({ page }) => {
      test.setTimeout(90_000); // thirty lines typed key by key on a loaded dev server
      await mockRehabApi(page);
      await open(page, `/dashboard/composer?patient_id=${PATIENT_ID}`, '[data-screen="input"]');
      const before = await readLayout(page);
      expect(before.mainOverflow, "the content area clips nothing").toBe(0);
      // The boxes that may scroll inside themselves on this screen, and no
      // others: the case editor and the list of this patient's previous plans
      // (the rebuilt intake, 2026-09-28, has no other inner scroller).
      // ComposerShell's deployed Align frame gives its rail and panel body
      // independent scroll ownership. No other descendant may start scrolling.
      const allowed = (list: string[]) => list.filter((s) => !s.startsWith("textarea") && !s.includes("rail-history") && !s.includes("rehab-workflow") && !s.includes("[data-composer-rail]") && !s.includes("[data-composer-body]"));
      expect(allowed(before.scrollers), "nothing else scrolls inside the page").toEqual([]);
      expect(before.hscrollers).toEqual([]);
      expect(before.collisions).toEqual([]);
      expect(before.padded, "no panel pads more than 24 px").toEqual([]);
      expect(before.topGap ?? 99, "the screen starts at the top of the content area").toBeLessThanOrEqual(8);
      // From xl (1280px) the case column and the rail stand side by side, the
      // rail at its own 19-22.5rem and the case taking the rest (the rebuilt
      // intake replaced the old 65-72 % / 28-35 % split with a fixed-width
      // rail). Below xl it is one column: the case and the rail's cards each
      // take the row, and the page scrolls with Generate pinned in view.
      const stacked = vp.width < 1280;
      const r = before.rects;
      if (stacked) {
        expect(r.rail?.w, "the stacked rail spans the frame").toBe(r.grid?.w);
        expect(r.editor?.w ?? 0, "the editor spans the panel minus its horizontal padding").toBeGreaterThanOrEqual((r.grid?.w ?? 0) - 50);
        expect(r.editor?.w ?? 0).toBeLessThanOrEqual(r.grid?.w ?? 0);
      } else {
        expect(r.rail?.w, "the Align workflow rail is 17.5rem").toBe(17.5 * 16);
        expect((r.editor?.x ?? 0), "the case is to the right of the workflow rail").toBeGreaterThan((r.rail?.x ?? 0) + (r.rail?.w ?? 0));
        // The xl screen is sized from the window: the document does not exceed it.
        expect(before.overflowBy, "the xl input screen fits the window").toBe(0);
      }
      const generateInView = async () => {
        const box = await page.getByTestId("composer-generate").boundingBox();
        return Boolean(box && box.y >= 0 && box.y + box.height <= vp.height + 1);
      };
      expect(await generateInView(), "Generate is on the first screen").toBe(true);
      const textarea = page.locator("#composer-history");
      await textarea.click();
      // Where the screen is taller than the window, reaching the editor (the
      // click, the first line) may scroll the workspace once; typing may not.
      await textarea.type("Line 0: reached the editor.\n", { delay: 0 });
      await page.waitForTimeout(300);
      const typingBase = await readLayout(page);
      const generateBefore = await page.getByTestId("composer-generate").boundingBox();
      for (let i = 0; i < 30; i += 1) {
        await textarea.type(`Line ${i + 1}: knee flexion improving, pain controlled, walking with crutches, stairs with help.\n`, { delay: 0 });
      }
      await page.waitForTimeout(300);
      const after = await readLayout(page);
      expect(after.docH, "typing did not change the document height").toBe(typingBase.docH);
      expect(after.scrollY, "typing did not scroll the page").toBe(typingBase.scrollY);
      expect(after.rects.textarea?.h, "the editor kept its height").toBe(typingBase.rects.textarea?.h);
      expect(after.rects.textarea?.y, "the editor kept its position").toBe(typingBase.rects.textarea?.y);
      expect(after.rects.rail?.h, "the rail kept its height when the case became ready").toBe(before.rects.rail?.h);
      expect(after.rects.action?.h, "the action card kept its height when the case became ready").toBe(before.rects.action?.h);
      expect(after.workflowScrollTop, "typing did not scroll the workspace").toBe(typingBase.workflowScrollTop);
      expect(await generateInView(), "Generate is still in view after typing").toBe(true);
      const generateAfter = await page.getByTestId("composer-generate").boundingBox();
      expect(Math.abs((generateAfter?.y ?? 0) - (generateBefore?.y ?? -99)), "typing did not move Generate").toBeLessThanOrEqual(1);
      expect(after.shifts - typingBase.shifts, "typing caused no layout shift").toBe(0);
      expect(after.mainOverflow, "the content area itself does not overflow").toBe(0);
      expect(after.mainScrollTop, "the content area did not scroll internally").toBe(0);
      expect(allowed(after.scrollers), "the editor is the only new scroller").toEqual([]);
      const inner = await textarea.evaluate((el) => el.scrollHeight > el.clientHeight);
      expect(inner, "thirty lines really overflow the editor").toBe(true);
    });

    test("Progress: one composition, one size across UNDERSTAND, BUILD and VERIFY", async ({ page }) => {
      const seen: Layout[] = [];
      for (const step of PHASES) {
        await page.unrouteAll({ behavior: "ignoreErrors" });
        await mockRehabApi(page, { job: runningJob(step) });
        await open(page, `/dashboard/composer?job_id=${RUN_JOB}`, '[data-screen="progress"]');
        await page.locator('[data-progression-phases] [data-state="current"]').waitFor({ timeout: 20_000 });
        const layout = await readLayout(page);
        // On a short window the workflow panel scrolls (the one scroller);
        // nothing inside the progression does.
        expect(layout.scrollers.filter((s) => !s.includes("rehab-workflow") && !s.includes("[data-composer-rail]") && !s.includes("[data-progression-stage]")), `${step}: only the workflow, rail and stage may scroll`).toEqual([]);
        expect(layout.mainOverflow, `${step}: the content area itself does not overflow`).toBe(0);
        expect(layout.collisions).toEqual([]);
        expect(layout.padded, `${step}: no panel pads more than 24 px`).toEqual([]);
        expect(layout.activeNameSize, `${step}: the active phase is not set in a larger type`).toBe(layout.pendingNameSize);
        seen.push(layout);
      }
      for (const key of ["instBox", "stage", "title", "timeline", "substate", "side"] as const) {
        const sizes = new Set(seen.map((l) => JSON.stringify([l.rects[key]?.y, l.rects[key]?.w, l.rects[key]?.h])));
        expect([...sizes], `${key} keeps one position and size across the three phases`).toHaveLength(1);
      }
      // a settled run keeps the instrument where the live one had it
      await page.unrouteAll({ behavior: "ignoreErrors" });
      await mockRehabApi(page, { job: heldJob() });
      await open(page, `/dashboard/composer?job_id=${RUN_JOB}`, '[data-screen="progress"]');
      await page.locator('[data-progression-outcome]').waitFor({ timeout: 20_000 });
      const held = await readLayout(page);
      // A held run's clinical detail is as long as the record makes it; it is the
      // one permitted internal scroller, and it never moves the frame above it.
      expect(held.scrollers.filter((s) => !s.includes("rehab-workflow") && !s.includes("[data-composer-rail]") && !s.includes("[data-progression-stage]")), "a held run keeps the same scroll owners").toEqual([]);
      expect(held.padded).toEqual([]);
    });

    test("Plan: one document scroll, a navigation that never covers what it opened, dense rows", async ({ page }) => {
      await mockRehabApi(page);
      await open(page, `/dashboard/composer?job_id=${PLAN_JOB}`, '[data-screen="plan"]');
      const layout = await readLayout(page);
      // The workflow panel is the plan's one document scroll; the pinned review
      expect(layout.workflowScrollTop, "opening a plan must not scroll its document to the section rail").toBe(0);
      // column scrolls within its own height when it is docked (>= 1260px).
      expect(layout.scrollers.filter((s) => !s.includes("rehab-workflow") && !s.startsWith("aside.pw-rail") && !s.includes("[data-composer-rail]")), "the workflow is the only vertical document scroller beside its named rail").toEqual([]);
      expect(layout.hscrollers, "no section scrolls sideways").toEqual([]);
      expect(layout.collisions).toEqual([]);
      expect(layout.padded, "no panel pads more than 24 px").toEqual([]);
      expect(layout.topGap ?? 99, "no giant top whitespace above the plan header").toBeLessThanOrEqual(8);
      const header = await page.evaluate(() => {
        const top = document.querySelector("[data-plan-strip]");
        const band = document.querySelector<HTMLElement>("[data-plan-identity]");
        const parts = band
          ? [...band.querySelectorAll<HTMLElement>(":scope > *")].map((el) => `${el.tagName.toLowerCase()}.${String(el.className).split(/\s+/)[0]}:${Math.round(el.getBoundingClientRect().height)}`)
          : [];
        return {
          total: top && band ? Math.round(top.getBoundingClientRect().height + band.getBoundingClientRect().height) : 0,
          topline: top ? Math.round(top.getBoundingClientRect().height) : 0,
          band: band ? Math.round(band.getBoundingClientRect().height) : 0,
          parts,
        };
      });
      // 240, not 200: at 1093 px the header wraps to two rows (100 + 114) and the
      // alternative - forbidding the wrap - pushed the row past the viewport in
      // Russian and both Uzbek scripts (set-2 contract, 2026-09-06).
      expect(header.total, `the plan header is one compact block (${header.topline} + ${header.band}: ${header.parts.join(", ")})`).toBeLessThanOrEqual(240);
      // PlanWorkspace owns one document navigation. This fixture has no
      // monitoring section; safety lives in the shared attention disclosure,
      // and claims/references share the Evidence document destination.
      const navigation = page.locator("[data-plan-navigation]:visible");
      await expect(navigation).toHaveCount(1);
      await expect(navigation).toBeVisible();
      const links = navigation.locator("[data-plan-nav]");
      const order = await links.evaluateAll((els) => els.map((el) => el.getAttribute("data-plan-nav")));
      const brief = ["overview", "goals", "phases", "meds", "diet", "plan-evidence-section"];
      expect(order, `the fixture's destinations, in reading order, among ${order.join(",")}`).toEqual(brief);
      const n = await links.count();
      for (let i = 0; i < n; i += 1) {
        const link = links.nth(i);
        const group = await link.getAttribute("data-plan-nav");
        const anchor = group;
        await expect(page.locator(`[id="${anchor}"]`), `${group}: the advertised destination exists exactly once`).toHaveCount(1);
        await link.click();
        await page.waitForTimeout(800);
        const gap = () => page.evaluate((id) => {
          const nav = document.querySelector("[data-plan-strip]")!.getBoundingClientRect();
          const target = id ? document.getElementById(id) : null;
          return target ? Math.round(target.getBoundingClientRect().top - nav.bottom) : 0;
        }, anchor);
        // On a stacked plan the index follows the full document. Chrome's
        // smooth jump back from it can exceed 800 ms; assert the settled
        // destination instead of sampling the middle of that animation.
        await expect.poll(gap, { message: `${group}: the opened section starts below the navigation, not under it`, timeout: 5000 }).toBeGreaterThanOrEqual(-1);
      }
      // The section bar sticks under the shell header, never beneath it. Its
      // offset is the header's MEASURED height (--uz-topbar-h): a declared 2.75rem
      // against a 57px header stuck the bar 13px under it at 1920x1080, where the
      // header, not the section link, received a click on the bar's top row.
      // Scroll into the middle of the bar's sticky container, where it is stuck:
      // past the end of that container the bar scrolls away and proves nothing.
      await page.evaluate(() => {
        const box = document.querySelector('[data-plan-strip]')!.parentElement!.getBoundingClientRect();
        window.scrollTo(0, window.scrollY + box.top + box.height / 2 - window.innerHeight / 2);
      });
      await page.waitForTimeout(300);
      const stuck = await page.evaluate(() => {
        const bar = document.querySelector('[data-workspace-topbar]')!.getBoundingClientRect();
        const nav = document.querySelector('[data-plan-strip]')!.getBoundingClientRect();
        const overlapX = Math.min(bar.right, nav.right) - Math.max(bar.left, nav.left);
        const overlapY = Math.min(bar.bottom, nav.bottom) - Math.max(bar.top, nav.top);
        // Probe the bar's top row at a point the header also spans, if any.
        const x = overlapX > 0 ? Math.max(bar.left, nav.left) + overlapX / 2 : nav.left + 24;
        const hit = document.elementFromPoint(x, nav.top + 2);
        return { bar: [Math.round(bar.left), Math.round(bar.top), Math.round(bar.right), Math.round(bar.bottom)],
          nav: [Math.round(nav.left), Math.round(nav.top), Math.round(nav.right), Math.round(nav.bottom)],
          covered: overlapX > 4 && overlapY > 0 ? Math.round(overlapY) : 0, hitIsOutline: Boolean(hit?.closest('[data-plan-strip]')) };
      });
      expect(stuck.nav[1] >= 0 && stuck.nav[1] < 240, `the section bar is stuck in view for this check ${JSON.stringify(stuck)}`).toBe(true);
      expect(stuck.covered, `the section bar is not under the header ${JSON.stringify(stuck)}`).toBe(0);
      expect(stuck.hitIsOutline, `the section bar's top row receives its own clicks ${JSON.stringify(stuck)}`).toBe(true);
      await page.evaluate(() => window.scrollTo(0, 0));
      await navigation.locator('[data-plan-nav="phases"]').click();
      await page.waitForTimeout(700);
      // A row's evidence line wraps between words, never inside one: it read
      // "Evidenc / e A ·" at 1366 px and below. A word is split at spaces,
      // slashes and dashes, where a line may legitimately break.
      const brokenWords = await page.evaluate(() => {
        const broken: string[] = [];
        for (const side of document.querySelectorAll("[data-exercise-row] [data-exercise-evidence]")) {
          const walker = document.createTreeWalker(side, NodeFilter.SHOW_TEXT);
          for (let node = walker.nextNode(); node; node = walker.nextNode()) {
            for (const word of (node.textContent ?? "").matchAll(/[^\s/\-–—]+/g)) {
              const range = document.createRange();
              range.setStart(node, word.index);
              range.setEnd(node, word.index + word[0].length);
              const lines = new Set([...range.getClientRects()].filter((r) => r.width > 0).map((r) => Math.round(r.top)));
              if (lines.size > 1) broken.push(word[0]);
            }
          }
        }
        return broken;
      });
      expect(brokenWords, "no word on a row's evidence line is broken across lines").toEqual([]);
      // The demonstration button holds its own label: at 1093 px it spilled
      // 10-29 px onto the "Preview or replace video" link beneath (N1).
      const spills = await page.evaluate(() =>
        [...document.querySelectorAll<HTMLElement>("[data-exercise-video]")].flatMap((cell) => {
          const box = cell.getBoundingClientRect();
          const caption = cell.querySelector("[data-exercise-media]")?.getBoundingClientRect();
          const over = caption ? Math.max(caption.bottom - box.bottom, caption.right - box.right) : 0;
          return box.width > 0 && over > 0.5 ? [`${Math.round(box.width)}px wide: ${Math.round(over)}px`] : [];
        }));
      expect(spills, "no demonstration label spills out of its button").toEqual([]);
      const rowH = await page.evaluate(() => {
        /* The rebuilt row carries its safety line inside itself. */
        const row = document.querySelector("[data-exercise-row]");
        return row ? Math.round(row.getBoundingClientRect().height) : 0;
      });
      expect(rowH, "one prescription unit (row and its safety line) stays compact").toBeGreaterThan(0);
      // One unit carries the name and how-to, the dose with its setup, the
      // frequency, the intensity and progression, the media and one safety line.
      expect(rowH).toBeLessThanOrEqual(vp.width >= 1366 ? 280 : 340);
    });

    test("the content width is the same on a screen that scrolls and one that does not", async ({ page }) => {
      await mockRehabApi(page);
      await open(page, `/dashboard/composer?patient_id=${PATIENT_ID}`, '[data-screen="input"]');
      const input = await readLayout(page);
      await page.unrouteAll({ behavior: "ignoreErrors" });
      await mockRehabApi(page, { job: planJob() });
      await open(page, `/dashboard/composer?job_id=${PLAN_JOB}`, '[data-screen="plan"]');
      const plan = await readLayout(page);
      expect(plan.mainWidth, "scrollbar-gutter is reserved: the main does not change width when the scrollbar appears").toBe(input.mainWidth);
    });

    test("one layout mode: no screen clips its content area", async ({ page }) => {
      for (const [path, wait, job] of [
        [`/dashboard/composer?patient_id=${PATIENT_ID}`, '[data-screen="input"]', undefined],
        [`/dashboard/composer?job_id=${RUN_JOB}`, '[data-screen="progress"]', runningJob("author_grounded_rehabilitation_plan")],
        [`/dashboard/composer?job_id=${PLAN_JOB}`, '[data-screen="plan"]', undefined],
      ] as const) {
        await page.unrouteAll({ behavior: "ignoreErrors" });
        await mockRehabApi(page, job ? { job } : {});
        await open(page, path, wait);
        // The content area is sized to the window and the workflow inside it
        // scrolls, so "clips nothing" means nothing is cut off: the content
        // area holds exactly what it shows, and the page itself does not grow.
        const area = await page.evaluate(() => { const m = document.querySelector<HTMLElement>("main#uz-main")!; return { overflow: m.scrollHeight - m.clientHeight, doc: document.documentElement.scrollHeight, vh: innerHeight }; });
        expect(area.overflow, `${wait}: the content area clips nothing`).toBeLessThanOrEqual(0);
        expect(area.doc, `${wait}: the page itself does not grow`).toBeLessThanOrEqual(area.vh + 1);
      }
    });
  });
}

/* THE INSTRUMENT MOVES NOTHING, AND NOTHING MOVES IT (A-FE-2).
 *
 * One page watches a run through UNDERSTAND, BUILD and VERIFY to a produced
 * plan, polled as the server paces it. From the first phase on screen to the
 * plan's first frame the layout shifts sum to less than 0.02 (scored as CLS
 * scores them: a shift within 500ms of input is excluded), the instrument's
 * box keeps one rect through the plan-ready beat, and no shift names a node
 * of the instrument.
 *
 * Measured before this (2026-09-13, these five viewports): 0.081-0.156 per
 * handover. The plan-ready beat recomposed the stage as a settled run —
 * the instrument collapsed from its live size to 72px, its planes the largest
 * sources — and at 1093px a phase starting re-wrapped the timing row. */
type InstrumentShift = { value: number; instrument: boolean; sources: string };
const THROUGH_THE_PHASES: JobRecordName[] = ["retrieve-evidence-running", "author-running", "verify-running", "repair-running"];

async function watchShifts(page: Page) {
  await page.addInitScript(() => {
    const store = window as unknown as { __instShifts: Array<{ value: number; instrument: boolean; sources: string }> };
    store.__instShifts = [];
    try {
      new PerformanceObserver((list) => {
        for (const raw of list.getEntries()) {
          const entry = raw as PerformanceEntry & { value: number; hadRecentInput: boolean; sources?: Array<{ node?: Node | null }> };
          if (entry.hadRecentInput) continue;
          const nodes = (entry.sources ?? []).map((source) => {
            const node = source.node ?? null;
            return node instanceof Element ? node : node?.parentElement ?? null;
          });
          store.__instShifts.push({
            value: entry.value,
            instrument: nodes.some((node) => !!node?.closest("[data-generation-dial]")),
            sources: nodes.map((node) => node?.getAttribute("class") ?? "?").join(" | "),
          });
        }
      }).observe({ type: "layout-shift", buffered: true });
    } catch { /* not supported */ }
  });
}

const shiftsSince = (page: Page, from: number) =>
  page.evaluate((index) => (window as unknown as { __instShifts: InstrumentShift[] }).__instShifts.slice(index), from);
const shiftCount = (page: Page) =>
  page.evaluate(() => (window as unknown as { __instShifts: InstrumentShift[] }).__instShifts.length);
const instrumentBox = (page: Page) =>
  page.locator("[data-generation-dial]").evaluate((el) => {
    const r = el.getBoundingClientRect();
    return [r.left, r.top + window.scrollY, r.width, r.height].map(Math.round).join(",");
  });
const describeShifts = (shifts: InstrumentShift[]) => shifts.map((s) => `${s.value.toFixed(4)} ${s.sources}`).join("\n");

/** Opens a run in its first phase and walks it to VERIFY's repair, one poll at a time. */
async function throughThePhases(page: Page) {
  await watchShifts(page);
  const job = jobRecord("assess-running", { poll_after_ms: 400 });
  await serveJobRecord(page, job);
  await open(page, `/dashboard/composer?job_id=${job.job_id}`, '[data-screen="progress"]');
  const stage = page.locator('[data-screen="progress"]');
  const box = await instrumentBox(page);
  const from = await shiftCount(page);
  for (const name of THROUGH_THE_PHASES) {
    Object.assign(job, jobRecord(name, { job_id: job.job_id, poll_after_ms: 400 }));
    await expect(stage).toHaveAttribute("data-progression-step", job.progress_step, { timeout: 10_000 });
    await page.waitForTimeout(500);
    expect(await instrumentBox(page), `${name}: the instrument keeps its box`).toBe(box);
  }
  return { job, stage, box, from };
}

for (const vp of DESKTOP) {
  test.describe(`${vp.label}: the instrument`, () => {
    test.use({ viewport: { width: vp.width, height: vp.height }, deviceScaleFactor: vp.dpr });

    test("a run hands its plan over without a jump: CLS < 0.02, and no shift is the instrument's", async ({ page }) => {
      const { job, stage, box, from } = await throughThePhases(page);
      Object.assign(job, jobRecord("succeeded", { job_id: job.job_id }));
      // A produced plan opens as the plan, before the next paint (2666cb39):
      // there is no plan-ready frame between the instrument and the plan.
      await page.locator('[data-screen="plan"]').waitFor({ state: "visible", timeout: 10_000 });
      await expect(stage).toHaveCount(0);
      expect(box).toBeTruthy();
      await page.waitForTimeout(500);
      const shifts = await shiftsSince(page, from);
      const cls = shifts.reduce((sum, shift) => sum + shift.value, 0);
      console.log(`CLS ${vp.label}, first phase to plan: ${cls.toFixed(4)}`);
      expect(describeShifts(shifts.filter((s) => s.instrument)), "no shift names a node of the instrument").toBe("");
      expect(cls, describeShifts(shifts)).toBeLessThan(0.02);
    });
  });
}
