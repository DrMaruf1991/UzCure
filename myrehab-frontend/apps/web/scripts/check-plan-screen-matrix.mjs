/**
 * The Generated Plan screen, measured on the LIVE deployed system, across the
 * viewports the owner named and the four languages the product ships in.
 *
 * Real Google Chrome via Playwright, because the interactive window on this
 * machine reported a zero-width viewport and every measurement taken through it
 * was therefore worthless. A deterministic viewport is not a convenience here —
 * it is the only way "1366x768 passes" can mean anything.
 *
 *   node scripts/check-plan-screen-matrix.mjs <appOrigin> <apiOrigin> <job,job,...>
 *
 * Asserts, per job per viewport:
 *   - nothing in the plan region overflows its own box
 *   - the document never scrolls sideways
 *   - the instruments the plan screen promises are actually drawn
 * and records page height and the reading column's width so a regression in
 * density is visible rather than argued about.
 */
import { chromium } from "playwright";
import { browserBarrierArgs, installNodeBarrier } from "./lib/production-barrier.mjs";

// Production network barrier (scripts/lib/production-barrier.mjs): Node network
// calls and the Chrome launched below cannot reach uzcure.com outside UZCURE_LIVE_READ=1.
installNodeBarrier();

const [app, api, jobsArg] = process.argv.slice(2);
if (!app || !api || !jobsArg) {
  console.log("usage: node scripts/check-plan-screen-matrix.mjs <appOrigin> <apiOrigin> <job,job,...>");
  process.exit(2);
}
const wanted = jobsArg.split(",").map((s) => s.trim()).filter(Boolean);

const VIEWPORTS = [
  { w: 1366, h: 768, name: "1366x768" },
  { w: 1440, h: 900, name: "1440x900" },
  { w: 1536, h: 864, name: "1536x864" },
  { w: 1600, h: 900, name: "1600x900" },
  { w: 1920, h: 1080, name: "1920x1080" },
];

const browser = await chromium.launch({ args: browserBarrierArgs(), channel: "chrome" });
const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
const page = await context.newPage();

// The Explore door, through the page so the cookies land where the app reads them.
await page.goto(`${app}/dashboard/composer`, { waitUntil: "domcontentloaded" });
const resolved = await page.evaluate(async ({ api, wanted }) => {
  await fetch(`${api}/api/auth/workspace-access`, {
    method: "POST", credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ role: "doctor" }),
  });
  const list = await (await fetch(`${api}/api/plans/jobs?limit=40`, { credentials: "include" })).json();
  const out = {};
  for (const prefix of wanted) {
    const hit = (list.items || []).find((i) => i.job_id.startsWith(prefix));
    if (hit) out[prefix] = { id: hit.job_id, status: hit.status };
  }
  return out;
}, { api, wanted });

const build = await page.evaluate(() => fetch("/build.json").then((r) => r.text()));
console.log(`APP ${build.trim()}`);
console.log(`jobs resolved: ${Object.keys(resolved).join(" ") || "NONE"}\n`);

const rows = [];
for (const prefix of wanted) {
  const job = resolved[prefix];
  if (!job) { console.log(`${prefix}: NOT FOUND`); continue; }
  for (const vp of VIEWPORTS) {
    await page.setViewportSize({ width: vp.w, height: vp.h });
    /* domcontentloaded, not networkidle: this app polls, so networkidle is not
       a state it reliably reaches -- measured, it can take over 90s and time
       out. The selector below is the real readiness signal. */
    await page.goto(`${app}/dashboard/composer?job_id=${job.id}`, { waitUntil: "domcontentloaded" });
    /* A SWALLOWED TIMEOUT USED TO BE REPORTED AS A PASS.
       This was `.catch(() => {})`, so when the plan did not render the script
       measured an empty page -- no overflow, no horizontal scroll -- and
       printed PASS. Seen on 2026-09-08: the Uzbek-Cyrillic job reported
       `col null, tiles 0, segs 0, insp n` at all five viewports and the run
       still ended "20 checks, 0 failing". A gate that passes when the thing
       under test is absent is worse than no gate. One retry, because the API
       does occasionally refuse a burst of requests; then it fails. */
    let rendered = true;
    try {
      await page.waitForSelector(".rg-plan-grid", { timeout: 30000 });
    } catch {
      await page.waitForTimeout(3000);
      await page.reload({ waitUntil: "domcontentloaded" });
      rendered = await page
        .waitForSelector(".rg-plan-grid", { timeout: 30000 })
        .then(() => true)
        .catch(() => false);
    }
    await page.waitForTimeout(1500);
    const m = await page.evaluate(() => {
      const de = document.documentElement;
      const vw = de.clientWidth;
      const grid = document.querySelector(".rg-plan-grid");
      const main = grid ? [...grid.children].find((c) => c.tagName === "DIV") : null;
      const overflowing = [...document.querySelectorAll(".rg-plan-grid *")]
        .filter((e) => e.scrollWidth > e.clientWidth + 2 && e.clientWidth > 0
          && !e.classList.contains("sr-only")
          && getComputedStyle(e).overflowX !== "auto"
          && getComputedStyle(e).overflowX !== "scroll")
        .map((e) => `${e.className.toString() || e.tagName} ${e.scrollWidth}>${e.clientWidth}`);
      return {
        vw,
        hScroll: de.scrollWidth > vw + 1,
        pageH: de.scrollHeight,
        mainW: main ? Math.round(main.getBoundingClientRect().width) : null,
        inspector: !!document.querySelector(".rg-inspector"),
        tiles: document.querySelectorAll(".rg-tile").length,
        segs: document.querySelectorAll(".rg-tl-seg").length,
        days: document.querySelectorAll(".rg-days").length,
        med: !!document.querySelector(".rg-medtbl"),
        overflowing: overflowing.slice(0, 4),
      };
    });
    rows.push({ job: prefix, vp: vp.name, rendered, ...m });
    /* The plan must actually be on the screen for any of the rest to mean
       anything: a grid, a reading column, and the tiles strip the plan screen
       promises. Absent, this is a failure, not a clean sheet. */
    const drew = rendered && m.mainW !== null && m.tiles > 0;
    const ok = drew && !m.hScroll && m.overflowing.length === 0;
    console.log(
      `${prefix} ${vp.name.padEnd(10)} ${ok ? "PASS" : "FAIL"}  ` +
      `page ${String(m.pageH).padStart(6)}  col ${String(m.mainW).padStart(5)}  ` +
      `tiles ${m.tiles} segs ${m.segs} days ${String(m.days).padStart(2)} ` +
      `insp ${m.inspector ? "y" : "n"} med ${m.med ? "y" : "n"}` +
      (drew ? "" : "  PLAN DID NOT RENDER") +
      (m.hScroll ? "  H-SCROLL" : "") +
      (m.overflowing.length ? `  OVERFLOW ${m.overflowing.join(" | ")}` : ""),
    );
  }
}

const failures = rows.filter(
  (r) => r.hScroll || r.overflowing.length || !r.rendered || r.mainW === null || r.tiles === 0,
);
console.log(`\n${rows.length} checks, ${failures.length} failing`);
await browser.close();
process.exit(failures.length ? 1 : 0);
