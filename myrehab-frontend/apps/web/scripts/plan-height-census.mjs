/**
 * Where the Generated Plan's height actually goes, section by section.
 *
 * "The page is too tall" is not actionable; "the overview strip is 1,223px and
 * repeats the six tiles above it" is. This measures every section of the live
 * screen and prints them largest first, so a cut is aimed rather than guessed.
 *
 *   node .probe/plan-height-census.mjs <appOrigin> <apiOrigin> <jobPrefix>
 */
import { chromium } from "playwright";
import { browserBarrierArgs, installNodeBarrier } from "./lib/production-barrier.mjs";

// Production network barrier (scripts/lib/production-barrier.mjs): Node network
// calls and the Chrome launched below cannot reach uzcure.com outside UZCURE_LIVE_READ=1.
installNodeBarrier();

const [app, api, prefix] = process.argv.slice(2);
const browser = await chromium.launch({ args: browserBarrierArgs(), channel: "chrome" });
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });

await page.goto(`${app}/dashboard/composer`, { waitUntil: "domcontentloaded" });
const id = await page.evaluate(async ({ api, prefix }) => {
  await fetch(`${api}/api/auth/workspace-access`, {
    method: "POST", credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ role: "doctor" }),
  });
  const list = await (await fetch(`${api}/api/plans/jobs?limit=40`, { credentials: "include" })).json();
  return ((list.items || []).find((i) => i.job_id.startsWith(prefix)) || {}).job_id || null;
}, { api, prefix });
if (!id) { console.log("job not found"); await browser.close(); process.exit(2); }

await page.goto(`${app}/dashboard/composer?job_id=${id}`, { waitUntil: "networkidle" });
await page.waitForSelector(".rg-plan-grid", { timeout: 30000 });
await page.waitForTimeout(1500);

const census = await page.evaluate(() => {
  const de = document.documentElement;
  const named = [];
  const grid = document.querySelector(".rg-plan-grid");
  const seen = new Set();
  const push = (label, el) => {
    if (!el || seen.has(el)) return;
    seen.add(el);
    named.push({ label, h: Math.round(el.getBoundingClientRect().height) });
  };
  push("band (patient + actions)", document.querySelector(".rg-band"));
  push("tiles (plan in numbers)", document.querySelector(".rg-tiles"));
  push("overview strip (prose)", document.querySelector(".rg-overview"));
  push("phase timeline figure", document.querySelector(".plan-viz"));
  push("section bar", document.querySelector(".rg-outline"));
  push("inspector", document.querySelector(".rg-inspector"));
  document.querySelectorAll(".plan-acc").forEach((el, i) => {
    const title = el.querySelector("h3, .rg-title, button")?.innerText?.split("\n")[0]?.trim();
    push(`section: ${title || "#" + i}`, el);
  });
  push("decision panel", document.querySelector(".plan-decision-panel"));
  return { pageH: de.scrollHeight, viewportH: de.clientHeight, gridH: grid ? Math.round(grid.getBoundingClientRect().height) : null, named };
});

console.log(`job ${prefix}  page ${census.pageH}px  = ${(census.pageH / census.viewportH).toFixed(1)} screens\n`);
console.log(`${"block".padEnd(46)}${"px".padStart(7)}${"share".padStart(8)}`);
console.log("-".repeat(61));
for (const row of census.named.sort((a, b) => b.h - a.h)) {
  if (row.h < 20) continue;
  console.log(`${row.label.slice(0, 45).padEnd(46)}${String(row.h).padStart(7)}${((100 * row.h) / census.pageH).toFixed(1).padStart(7)}%`);
}
await browser.close();
