/**
 * Do the doctor's screens fit the machines doctors actually use, and do they
 * hold still?
 *
 * The owner names three classes of machine: large office PCs, laptops and
 * Chromebooks. Chromebooks are the demanding case and the one nobody tests —
 * 1366x768 is the commonest panel, and Chrome's zoom is a per-site setting that
 * survives restarts, so a doctor who once pressed Ctrl+ is at 125% or 150%
 * forever. Zoom does not scale the window; it shrinks the CSS viewport. A
 * 1366x768 Chromebook at 150% presents the page 911x512 CSS pixels, which is
 * less vertical room than any phone in landscape.
 *
 * TWO SEPARATE QUESTIONS, because they have different answers per screen:
 *
 *   FIT     does the document exceed the viewport? The progression screen is
 *           required not to (it is one instrument, watched, not read). The
 *           input screen is a form and MAY scroll — a case history is prose.
 *   STILL   does the height change while nothing is happening? A height that
 *           moves under a reader is the scrollbar appearing and vanishing, the
 *           layout reflowing, the content jumping. That is a defect on every
 *           screen, including the ones allowed to scroll.
 *
 * Real Google Chrome through Playwright, because the interactive Chrome window
 * on this machine reports a zero-width viewport and every measurement taken
 * through it is worthless.
 *
 *   node scripts/check-screen-fit.mjs <appOrigin> <apiOrigin> [jobPrefix]
 */
import { chromium } from "playwright";
import { browserBarrierArgs, installNodeBarrier } from "./lib/production-barrier.mjs";

// Production network barrier (scripts/lib/production-barrier.mjs): Node network
// calls and the Chrome launched below cannot reach uzcure.com outside UZCURE_LIVE_READ=1.
installNodeBarrier();

const [app, api, jobPrefix] = process.argv.slice(2);
if (!app || !api) {
  console.log("usage: node scripts/check-screen-fit.mjs <appOrigin> <apiOrigin> [jobPrefix]");
  process.exit(2);
}

const VIEWPORTS = [
  { w: 2560, h: 1440, name: "office 2560x1440" },
  { w: 1920, h: 1080, name: "office 1920x1080" },
  { w: 1680, h: 1050, name: "laptop 1680x1050" },
  { w: 1600, h: 900, name: "laptop 1600x900" },
  { w: 1536, h: 864, name: "laptop 1536x864" },
  { w: 1440, h: 900, name: "laptop 1440x900" },
  { w: 1366, h: 768, name: "chromebook 1366x768" },
  { w: 1280, h: 800, name: "chromebook 1280x800" },
  { w: 1200, h: 811, name: "chromebook 3:2 1200x811" },
  { w: 1536, h: 864, name: "1920x1080 @125%" },
  { w: 1280, h: 720, name: "1920x1080 @150%" },
  { w: 1093, h: 614, name: "1366x768 @125%" },
  { w: 911, h: 512, name: "1366x768 @150%" },
  { w: 1024, h: 640, name: "1280x800 @125%" },
];

const MEASURE = () => {
  const de = document.documentElement;
  return {
    pageH: de.scrollHeight,
    viewH: de.clientHeight,
    viewW: de.clientWidth,
    vScroll: de.scrollHeight > de.clientHeight + 1,
    hScroll: de.scrollWidth > de.clientWidth + 1,
  };
};

const browser = await chromium.launch({ args: browserBarrierArgs(), channel: "chrome" });
const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
const page = await context.newPage();

await page.goto(`${app}/dashboard/composer`, { waitUntil: "domcontentloaded" });
const resolved = await page.evaluate(async ({ api, jobPrefix }) => {
  await fetch(`${api}/api/auth/workspace-access`, {
    method: "POST", credentials: "include",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify({ role: "doctor" }),
  });
  if (!jobPrefix) return null;
  const l = await (await fetch(`${api}/api/plans/jobs?limit=40`, { credentials: "include" })).json();
  return ((l.items || []).find((i) => i.job_id.startsWith(jobPrefix) && i.status === "succeeded") || {}).job_id || null;
}, { api, jobPrefix });

const SCREENS = [
  { id: "input", url: `${app}/dashboard/composer`, ready: ".rg-page", mustFit: false },
];
if (resolved) {
  SCREENS.push({ id: "plan", url: `${app}/dashboard/composer?job_id=${resolved}`, ready: ".rg-plan-grid", mustFit: false });
}

console.log(`app ${app}   plan job ${resolved ? resolved.slice(0, 8) : "(none given)"}\n`);

const failures = [];
for (const screen of SCREENS) {
  console.log(`── ${screen.id} ──`);
  for (const vp of VIEWPORTS) {
    await page.setViewportSize({ width: vp.w, height: vp.h });
    await page.goto(screen.url, { waitUntil: "networkidle" });
    await page.waitForSelector(screen.ready, { timeout: 30000 }).catch(() => {});
    await page.waitForTimeout(900);

    // Settle, then watch for a while with NOTHING happening. A height that
    // moves here is the screen jumping on its own.
    const heights = new Set();
    let m = null;
    for (let i = 0; i < 6; i++) {
      m = await page.evaluate(MEASURE);
      heights.add(m.pageH);
      await page.waitForTimeout(450);
    }
    const still = heights.size === 1;
    const fits = !m.vScroll;
    const bad = m.hScroll || !still || (screen.mustFit && !fits);
    if (bad) failures.push(`${screen.id} ${vp.name}`);
    console.log(
      `  ${bad ? "FAIL" : "PASS"}  ${vp.name.padEnd(24)} ` +
        `page ${String(m.pageH).padStart(6)}  view ${String(m.viewH).padStart(5)}  ` +
        `${fits ? "fits    " : `scrolls ${String(m.pageH - m.viewH).padStart(5)}px`}  ` +
        `${still ? "still" : `JUMPS ${[...heights].sort((a, b) => a - b).join("/")}`}` +
        (m.hScroll ? "  H-SCROLL" : ""),
    );
  }
  console.log("");
}

console.log(`${SCREENS.length * VIEWPORTS.length} checks, ${failures.length} failing`);
if (failures.length) console.log("  " + failures.join("\n  "));
await browser.close();
process.exit(failures.length ? 1 : 0);
