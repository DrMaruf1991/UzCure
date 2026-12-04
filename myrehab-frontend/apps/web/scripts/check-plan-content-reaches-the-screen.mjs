/**
 * Every clinical string the server sent, looked for on the rendered screen.
 *
 * WHY THIS EXISTS, AND WHY THE OTHER TWO GATES COULD NOT FIND IT
 *
 * `check-plan-payload-coverage` asks whether a FIELD NAME appears somewhere in
 * the components. `check-plan-field-readers` asks whether the reader matches
 * the declared type. Both are static, and both were green while this was true
 * on production:
 *
 *     entities.py     reassessment: list[str]
 *     plan-workspace  const reassessment = text(result.reassessment);
 *
 * `text()` returns "" for a list, the section was gated on that empty string,
 * and so the reassessment instructions -- when to re-measure knee range, which
 * functional tests to repeat, when to bring the review forward -- rendered on
 * no plan ever generated, in any of the four languages.
 *
 * This gate asks the only question that finally matters: did the TEXT reach the
 * doctor? It reads a real delivered plan from the API, opens the screen in real
 * Chrome, expands everything expandable, and looks for each clinical string in
 * what the page actually renders.
 *
 * TWO THINGS IT DELIBERATELY DOES NOT ASSERT ON, both learned by getting them
 * wrong first:
 *
 *   CASE            `innerText` returns rendered text, so a CSS text-transform
 *                   has already been applied: the phase duration is "Weeks 3-6
 *                   after surgery" in the payload and "WEEKS 3-6 AFTER SURGERY"
 *                   on screen. Comparing case-sensitively reported two phase
 *                   durations as dropped that a doctor can plainly read.
 *   MACHINE TOKENS  `repetition_based`, `scheduler_daily_default` and the
 *                   like are enum values rendered through the locale corpus, so
 *                   the raw token is never on screen and should not be.
 *
 *   node scripts/check-plan-content-reaches-the-screen.mjs <appOrigin> <apiOrigin> <job,job,...>
 */
import { chromium } from "playwright";
import { browserBarrierArgs, installNodeBarrier } from "./lib/production-barrier.mjs";

// Production network barrier (scripts/lib/production-barrier.mjs): Node network
// calls and the Chrome launched below cannot reach uzcure.com outside UZCURE_LIVE_READ=1.
installNodeBarrier();

const [app, api, jobsArg] = process.argv.slice(2);
if (!app || !api || !jobsArg) {
  console.log(
    "usage: node scripts/check-plan-content-reaches-the-screen.mjs <appOrigin> <apiOrigin> <job,job,...>",
  );
  process.exit(2);
}
const prefixes = jobsArg.split(",").map((s) => s.trim()).filter(Boolean);

/* Identifiers, codes and machine fields are not clinical prose. Asserting on
   them would produce noise, and a noisy gate is one people learn to ignore. */
const SKIP_KEYS = new Set([
  "job_id", "plan_id", "patient_id", "exercise_id", "finding_id", "source_id",
  "output_language", "code", "verdict", "decision", "escalation_level", "state",
  "status", "video_url", "media_url", "url", "id", "__meta", "actions",
  "ai_disclosure", "claim_provenance", "start_date", "reward_day",
]);

const norm = (s) => s.replace(/\s+/g, " ").trim();

function clinicalStrings(node, path, out) {
  if (node === null || node === undefined) return out;
  if (Array.isArray(node)) {
    node.forEach((v, i) => clinicalStrings(v, `${path}[${i}]`, out));
    return out;
  }
  if (typeof node === "object") {
    for (const [k, v] of Object.entries(node)) {
      if (SKIP_KEYS.has(k)) continue;
      clinicalStrings(v, path ? `${path}.${k}` : k, out);
    }
    return out;
  }
  if (typeof node !== "string") return out;
  const s = norm(node);
  if (s.length < 12) return out; // too short to be prose
  if (!/[A-Za-zЀ-ӿ]{4}/.test(s)) return out; // a bare code or number
  if (!s.includes(" ") && /^[a-z0-9]+(?:_[a-z0-9]+)+$/.test(s)) return out; // machine token
  out.push({ path, text: s });
  return out;
}

const browser = await chromium.launch({ args: browserBarrierArgs(), channel: "chrome" });
const context = await browser.newContext({ viewport: { width: 1600, height: 900 } });
const page = await context.newPage();
await page.goto(`${app}/dashboard/composer`, { waitUntil: "domcontentloaded" });
await page.evaluate(async (api) => {
  await fetch(`${api}/api/auth/workspace-access`, {
    method: "POST", credentials: "include",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify({ role: "doctor" }),
  });
}, api);

let totalMissing = 0;
let checked = 0;
for (const prefix of prefixes) {
  const job = await page.evaluate(async ({ api, prefix }) => {
    const l = await (await fetch(`${api}/api/plans/jobs?limit=40`, { credentials: "include" })).json();
    const hit = (l.items || []).find((i) => i.job_id.startsWith(prefix));
    if (!hit) return null;
    return await (await fetch(`${api}/api/plans/jobs/${hit.job_id}`, { credentials: "include" })).json();
  }, { api, prefix });

  if (!job || !job.result) {
    console.log(`${prefix}: no delivered plan to check`);
    continue;
  }

  await page.goto(`${app}/dashboard/composer?job_id=${job.job_id}`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector(".rg-plan-grid", { timeout: 60000 });
  await page.waitForTimeout(2000);
  // Open everything that opens, twice, so a fold is never mistaken for a drop.
  for (let pass = 0; pass < 2; pass++) {
    await page.evaluate(() => {
      for (const d of document.querySelectorAll("details")) d.open = true;
      for (const b of document.querySelectorAll('[aria-expanded="false"]')) b.click?.();
    });
    await page.waitForTimeout(900);
  }

  const rendered = (
    await page.evaluate(() => (document.body.innerText || "").replace(/\s+/g, " "))
  ).toLowerCase();

  const strings = clinicalStrings(job.result, "", []);
  const missing = strings.filter((row) => !rendered.includes(norm(row.text).slice(0, 60).toLowerCase()));
  checked++;
  totalMissing += missing.length;

  console.log(
    `${prefix}  lang ${job.result.output_language}  ` +
      `${strings.length - missing.length}/${strings.length} clinical strings on screen` +
      (missing.length ? `  ${missing.length} MISSING` : ""),
  );
  const byField = new Map();
  for (const m of missing) {
    const field = m.path.split(/[.[]/)[0] || "(root)";
    if (!byField.has(field)) byField.set(field, []);
    byField.get(field).push(m);
  }
  for (const [field, rows] of [...byField.entries()].sort((a, b) => b[1].length - a[1].length)) {
    console.log(`    ${field}  (${rows.length})`);
    for (const r of rows.slice(0, 4)) console.log(`      ${r.path}\n        ${r.text.slice(0, 110)}`);
  }
}

console.log(`\n${checked} plan(s) checked, ${totalMissing} clinical string(s) not on the screen`);
await browser.close();
process.exit(totalMissing ? 1 : 0);
