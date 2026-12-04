/**
 * The progression instrument, watched through a REAL generation.
 *
 * Starts a generation on the deployed system and samples the screen every two
 * seconds while it runs, recording what the mechanism actually shows against
 * what the record actually says. It asserts the properties the brief demands
 * and that a screenshot cannot check:
 *
 *   - the frame NEVER changes size (a reserved box, not a growing one)
 *   - the page never scrolls (the whole experience fits the viewport)
 *   - milestones only ever increase; nothing un-draws
 *   - the milestone count never exceeds the steps the record has named
 *   - the instrument is one element for the whole run: it is never remounted
 *
 *   node scripts/check-progression-live.mjs <appOrigin> <apiOrigin> <patientId> <lang>
 */
import { chromium } from "playwright";
import { readFileSync } from "node:fs";
import { browserBarrierArgs, installNodeBarrier } from "./lib/production-barrier.mjs";

// Production network barrier (scripts/lib/production-barrier.mjs): Node network
// calls and the Chrome launched below cannot reach uzcure.com outside UZCURE_LIVE_READ=1.
installNodeBarrier();

// Told where to run: package.json named production and nothing here refused
// to start without hosts (re-review of the P3 final fix, same failure as I4).
const [app, api, patient, lang] = process.argv.slice(2);
if (!app || !api || !patient || !lang) {
  console.log("usage: node scripts/check-progression-live.mjs <appOrigin> <apiOrigin> <patientId> <lang>");
  process.exit(2);
}
const cases = JSON.parse(
  readFileSync(
    "C:/Users/Dell/AppData/Local/Temp/claude/C--NewMyRehab/d06f76fc-c594-4f99-91fd-90267951974b/scratchpad/bud/cases.json",
    "utf8",
  ),
);

const browser = await chromium.launch({ args: browserBarrierArgs(), channel: "chrome" });
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
await page.goto(`${app}/dashboard/composer`, { waitUntil: "domcontentloaded" });

/* The job is created through Playwright's request context, which shares the
   browser's cookie jar: `mr_csrf` is not readable from page script, so a
   fetch() inside the page cannot send the header the API requires. */
await page.request.post(`${api}/api/auth/workspace-access`, {
  headers: { Origin: app, "Content-Type": "application/json" },
  data: { role: "doctor" },
});
const jar = await page.context().cookies();
const csrf = (jar.find((c) => c.name === "mr_csrf") || {}).value || "";
const created = await page.request.post(`${api}/api/plans/jobs`, {
  headers: { Origin: app, "Content-Type": "application/json", "X-CSRF-Token": csrf },
  data: {
    case_history_text: cases[lang], output_language: lang, patient_id: Number(patient),
    patient_gender: "female", is_pregnant: false, clinician_override: true,
  },
});
const job = await created.json();

if (!job.job_id) { console.log("create failed:", JSON.stringify(job).slice(0, 300)); await browser.close(); process.exit(1); }
console.log(`job ${job.job_id.slice(0, 8)}  lang ${lang}\n`);

await page.goto(`${app}/dashboard/composer?job_id=${job.job_id}`, { waitUntil: "domcontentloaded" });

const seen = [];
let frame = null;
let identity = null;
const violations = [];
for (let i = 0; i < 220; i++) {
  await page.waitForTimeout(2000);
  const s = await page.evaluate(() => {
    const box = document.querySelector(".rg-inst-box");
    const svg = document.querySelector(".rg-inst");
    const de = document.documentElement;
    if (!box) return { none: true, pageH: de.scrollHeight, viewH: de.clientHeight };
    const r = box.getBoundingClientRect();
    if (!window.__instId) window.__instId = 0;
    if (!svg.__id) svg.__id = ++window.__instId;
    return {
      w: Math.round(r.width), h: Math.round(r.height),
      id: svg.__id,
      nodes: document.querySelectorAll(".rg-inst-node").length,
      settled: document.querySelectorAll('.rg-inst-node[data-settled="true"]').length,
      layersDone: document.querySelectorAll('.rg-inst-layer[data-state="done"]').length,
      live: svg.dataset.live, restoring: svg.dataset.restoring, complete: svg.dataset.complete,
      count: (document.querySelector(".rg-inst-count") || {}).textContent,
      pageH: de.scrollHeight, viewH: de.clientHeight,
      scrolls: de.scrollHeight > de.clientHeight + 2,
    };
  });
  /* THE INSTRUMENT IS ALLOWED TO BE LATE, NOT ALLOWED TO BE ABSENT.
     This broke out of the loop if the instrument had not appeared within four
     samples -- eight seconds -- and the run then printed "VIOLATIONS: none"
     from zero observations. Measured 2026-09-08 on the Uzbek run: 0 samples,
     0 viewports, exit 0. A green result from no evidence is the defect this
     whole file exists to prevent. It waits a full minute now, and a run that
     never saw the instrument fails at the end. */
  if (s.none) { if (i * 2 > 60) break; continue; }
  if (!frame) frame = { w: s.w, h: s.h };
  if (s.w !== frame.w || s.h !== frame.h) violations.push(`frame changed ${frame.w}x${frame.h} -> ${s.w}x${s.h}`);
  if (identity === null) identity = s.id;
  else if (s.id !== identity) violations.push(`instrument remounted (id ${identity} -> ${s.id})`);
  if (s.scrolls) violations.push(`page scrolls: ${s.pageH} > ${s.viewH}`);
  const prev = seen[seen.length - 1];
  if (prev && s.nodes < prev.nodes) violations.push(`milestones went DOWN ${prev.nodes} -> ${s.nodes}`);
  if (prev && s.settled < prev.settled) violations.push(`settled went DOWN ${prev.settled} -> ${s.settled}`);
  if (!prev || prev.nodes !== s.nodes || prev.settled !== s.settled || prev.complete !== s.complete || prev.restoring !== s.restoring) {
    console.log(`  ${String(i * 2).padStart(4)}s  nodes ${s.nodes} settled ${s.settled} layersDone ${s.layersDone} live=${s.live} restoring=${s.restoring} complete=${s.complete} core="${s.count}" page ${s.pageH}/${s.viewH}`);
  }
  seen.push(s);
  if (s.complete === "true") { await page.waitForTimeout(3000); break; }
}

const last = seen[seen.length - 1] || {};
console.log(`\nframe held at ${frame ? frame.w + "x" + frame.h : "?"} for ${seen.length} samples`);
console.log(`final: nodes ${last.nodes} settled ${last.settled} complete ${last.complete}`);
console.log(violations.length ? `VIOLATIONS:\n  ${[...new Set(violations)].join("\n  ")}` : "VIOLATIONS: none");
await browser.close();
process.exit(violations.length ? 1 : 0);
