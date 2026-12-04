/**
 * NOTHING ON THE PROGRESSION SCREEN IS CLIPPED.
 *
 * WHY THIS EXISTS, AND WHY THE FIT GATE DID NOT CATCH IT
 *
 * The screen-fit gate compares document.scrollHeight with clientHeight and
 * passes when the page does not scroll. The progression screen never scrolls,
 * by construction: the screen-fit contract puts it in a frame with
 * `overflow: hidden`. So a stage whose CONTENT is taller than that frame does
 * not scroll and does not grow — it is silently cut off, and every fit
 * measurement reports "fits".
 *
 * Measured on the deployed build at 1366x768: stage box 652px, stage content
 * 701px, and the elapsed-time and per-phase timing row cut off at the bottom
 * edge. 68 live cells had reported "fits". They were answering a different
 * question.
 *
 * This asks the right one: for every child of the stage, is its bottom inside
 * the stage's own box? And is the stage's scrollHeight within its client box?
 *
 *   node scripts/check-stage-budget.mjs <appOrigin> <apiOrigin> [jobPrefix]
 */
import { chromium } from "playwright";
import { browserBarrierArgs, installNodeBarrier } from "./lib/production-barrier.mjs";

// Production network barrier (scripts/lib/production-barrier.mjs): Node network
// calls and the Chrome launched below cannot reach uzcure.com outside UZCURE_LIVE_READ=1.
installNodeBarrier();

const [app, api, jobPrefix] = process.argv.slice(2);
if (!app || !api) {
  console.log("usage: node scripts/check-stage-budget.mjs <app> <api> [jobPrefix]");
  process.exit(2);
}

/* Every panel the owner named, plus the two zoom levels that shrink the CSS
   viewport rather than the window. */
const VIEWPORTS = [
  { w: 1920, h: 1080, name: "1920x1080" },
  { w: 1600, h: 900, name: "1600x900" },
  { w: 1536, h: 864, name: "1536x864" },
  { w: 1440, h: 900, name: "1440x900" },
  { w: 1366, h: 768, name: "1366x768" },
  { w: 1280, h: 800, name: "chromebook" },
  { w: 1200, h: 811, name: "chromebook 3:2" },
  { w: 1093, h: 614, name: "1366@125%" },
  { w: 911, h: 512, name: "1366@150%" },
  { w: 1280, h: 720, name: "1920@150%" },
];
const LANGS = ["en", "ru", "uz", "uz-Cyrl"];
const STEPS = {
  understanding: "assess_patient_context",
  constructing: "author_grounded_rehabilitation_plan",
  verifying: "verify_complete_artifact",
};

const MEASURE = () => {
  const stage = document.querySelector(".rg-stage");
  if (!stage) return null;
  const box = stage.getBoundingClientRect();
  const cut = [];
  for (const child of stage.children) {
    const r = child.getBoundingClientRect();
    if (r.height < 2) continue;
    const over = Math.round(r.bottom - box.bottom);
    if (over > 1) {
      cut.push(`${String(child.className).split(" ")[0]} cut off by ${over}px`);
    }
  }
  /* An element that is inside the stage box but whose own content overflows
     its own box is cut too — that is how a collapsed grid row hides text. */
  for (const el of stage.querySelectorAll("*")) {
    const cs = getComputedStyle(el);
    if (cs.overflow === "visible" || el.scrollHeight <= el.clientHeight + 2) continue;
    if (el.clientHeight < 2) continue;
    const text = (el.textContent || "").trim();
    if (text.length < 3) continue;
    cut.push(
      `${String(el.className).split(" ")[0]} hides ${el.scrollHeight - el.clientHeight}px of its own content`,
    );
  }
  /* CONTENT TALLER THAN THE BOX IS ONLY A DEFECT IF IT CANNOT BE REACHED.
     A stage that scrolls inside itself has cut nothing: the reader gets to it.
     A stage with `overflow: hidden` and content past its edge has. */
  const scrolls = ["auto", "scroll"].includes(getComputedStyle(stage).overflowY);
  return {
    boxH: Math.round(box.height),
    contentH: stage.scrollHeight,
    scrolls,
    overflow: scrolls ? 0 : stage.scrollHeight - Math.round(box.height),
    cut: scrolls ? [] : [...new Set(cut)].slice(0, 4),
  };
};

const browser = await chromium.launch({ args: browserBarrierArgs(), channel: "chrome" });
const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
const page = await context.newPage();
await page.goto(`${app}/dashboard/composer`, { waitUntil: "domcontentloaded" });
const jobId = await page.evaluate(
  async ({ api, jobPrefix }) => {
    await fetch(`${api}/api/auth/workspace-access`, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ role: "doctor" }),
    });
    const l = await (await fetch(`${api}/api/plans/jobs?limit=40`, { credentials: "include" })).json();
    const items = l.items || [];
    const found = jobPrefix
      ? items.find((i) => i.job_id.startsWith(jobPrefix))
      : items.find((i) => i.status === "succeeded" && i.verdict === "proceed");
    return found ? found.job_id : null;
  },
  { api, jobPrefix },
);
if (!jobId) {
  console.log("no succeeded job in the record to drive the screen with");
  await browser.close();
  process.exit(2);
}

let step = STEPS.constructing;
await page.route(`${api}/api/plans/jobs/${jobId}*`, async (route) => {
  const res = await route.fetch();
  const body = await res.json();
  await route.fulfill({
    response: res,
    body: JSON.stringify({
      ...body,
      status: "running",
      liveness: "live",
      progress_step: step,
      completed_at: null,
      result: null,
      verdict: null,
      phases: null,
    }),
  });
});

let failures = 0;
let cells = 0;
console.log(`job ${jobId.slice(0, 8)}\n`);
console.log(`${"viewport".padEnd(16)}${"lang".padEnd(9)}${"phase".padEnd(15)}${"box".padStart(6)}${"content".padStart(9)}  verdict`);
console.log("-".repeat(88));

for (const vp of VIEWPORTS) {
  await page.setViewportSize({ width: vp.w, height: vp.h });
  for (const lang of LANGS) {
    for (const [phase, name] of Object.entries(STEPS)) {
      step = name;
      await page.goto(`${app}/dashboard/composer?job_id=${jobId}`, { waitUntil: "domcontentloaded" });
      await page.evaluate((l) => {
        try {
          localStorage.setItem("uzcure.lang", l);
          localStorage.setItem("myrehab_lang", l);
        } catch {}
      }, lang);
      await page.reload({ waitUntil: "domcontentloaded" });
      const drew = await page
        .waitForSelector(".rg-stage", { timeout: 45000 })
        .then(() => true)
        .catch(() => false);
      if (!drew) {
        console.log(`${vp.name.padEnd(16)}${lang.padEnd(9)}${phase.padEnd(15)}${"DID NOT RENDER".padStart(15)}`);
        failures += 1;
        continue;
      }
      await page.waitForTimeout(1400);
      const m = await page.evaluate(MEASURE);
      cells += 1;
      const bad = m.overflow > 1 || m.cut.length > 0;
      if (bad) failures += 1;
      console.log(
        `${vp.name.padEnd(16)}${lang.padEnd(9)}${phase.padEnd(15)}` +
          `${String(m.boxH).padStart(6)}${String(m.contentH).padStart(9)}  ` +
          (bad ? `CUT ${m.cut.join(" | ")}` : m.scrolls && m.contentH > m.boxH ? "whole (scrolls in place)" : "whole"),
      );
    }
  }
}

console.log("-".repeat(88));
console.log(`${cells} cells, ${failures} with content cut off`);
await browser.close();
process.exit(failures ? 1 : 0);
