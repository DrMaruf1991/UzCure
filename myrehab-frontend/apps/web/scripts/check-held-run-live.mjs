// Live gate for the deployed HELD-RUN workflow on the site it is given, read-only.
//
// This lived in .probe/, which .gitignore excludes, so the one gate the deploy
// path ran on the held-run workflow existed on a single machine and in no
// repository. It is here with the others now: tracked, reviewable, and runnable
// by anyone who clones this. (deploy-verify.sh is still untracked for the same
// reason and still carries machine-absolute paths and a secret file reference;
// that one needs parameterising before it can move, and is reported, not moved.)
//
// Live probe of the deployed three-screen workflow, read-only.
// Enters the demo doctor workspace through the same loginless Explore door the
// UI uses (POST /api/auth/workspace-access), opens the owner's HELD job and a
// SUCCEEDED job, and asserts what Chrome renders. No generation is launched.
import { chromium } from "@playwright/test";
import assert from "node:assert/strict";
import { writeFileSync } from "node:fs";
import { browserBarrierArgs, installNodeBarrier } from "./lib/production-barrier.mjs";

// Production network barrier (scripts/lib/production-barrier.mjs): Node network
// calls and the Chrome launched below cannot reach uzcure.com outside UZCURE_LIVE_READ=1.
installNodeBarrier();

/* THE HOSTS ARE ARGUMENTS. They were production literals, so `npm run
   test:held-run` signed in to uzcure.com wherever it was meant to run (final
   review I4). Like check-stage-budget and check-design-ledger, it now refuses
   to start until it is told where. */
const [APP, API] = process.argv.slice(2, 4);
if (!APP || !API) {
  console.log("usage: node scripts/check-held-run-live.mjs <app> <api> [heldJob] [planJob] [outDir]");
  process.exit(2);
}
/* FIXTURES ARE DISCOVERED, NOT PINNED. This probe used to name two job ids and
   a patient id as literals. Jobs age out of the record: on 2026-09-08 both were
   gone from a 40-row list, so the gate spent 60s waiting for a screen that was
   never going to render and failed for a reason that had nothing to do with the
   build it was guarding. A gate that cries wolf is a gate that gets ignored.
   Ids may still be passed to pin a specific case; with none, the probe reads
   the live record and takes the newest job of each kind. */
const HELD_JOB = process.argv[4] || null;
const PLAN_JOB = process.argv[5] || null;
const OUT = process.argv[6] ?? ".";

const browser = await chromium.launch({ args: browserBarrierArgs(), channel: "chrome", headless: true });
const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
const findings = {};
try {
  const door = await context.request.post(`${API}/auth/workspace-access`, {
    headers: { Origin: APP, "Content-Type": "application/json" },
    data: { role: "doctor" },
  });
  assert.equal(door.status(), 200, "explore door refused");
  const body = await door.json();
  // The UI keeps the CSRF token per tab; reads do not need it, but mirror it anyway.
  const page = await context.newPage();
  await page.addInitScript((token) => {
    try { if (token) sessionStorage.setItem("uzcure.csrf", token); } catch {}
  }, body.csrf_token ?? null);

  const listed = await context.request.get(`${API}/plans/jobs?limit=40`, { headers: { Origin: APP } });
  assert.equal(listed.status(), 200, "jobs list refused");
  const jobs = (await listed.json()).items ?? [];
  const pick = (pinned, want, what) => {
    const found = pinned
      ? jobs.find((j) => j.job_id.startsWith(pinned))
      : jobs.find(want);
    assert.ok(found, pinned
      ? `${what}: job ${pinned} is no longer in the record (${jobs.length} jobs listed)`
      : `${what}: the record holds no such job among ${jobs.length} listed`);
    return found;
  };
  const held = pick(HELD_JOB, (j) => j.status === "needs_clinician_input", "held fixture");
  const plan = pick(PLAN_JOB, (j) => j.status === "succeeded" && j.verdict === "proceed", "plan fixture");
  findings.held_job = held.job_id.slice(0, 8);
  findings.plan_job = plan.job_id.slice(0, 8);
  findings.held_patient = String(held.patient_id);

  // ── Screen 2 for a HELD run: the progression states it, no fourth screen ──
  await page.goto(`${APP}/dashboard/composer?job_id=${held.job_id}`, { waitUntil: "domcontentloaded" });
  const dialog = page.locator('[data-screen="progress"]');
  await dialog.waitFor({ state: "visible", timeout: 60_000 });
  // The state is read once the record has been read: the first request after
  // a slot swap hits a cold worker, and reading the attribute the instant the
  // stage appears reads the loading state ("live") and calls it a regression.
  let state = await dialog.getAttribute("data-progression-state");
  for (let i = 0; i < 60 && state === "live"; i += 1) {
    await page.waitForTimeout(1000);
    state = await dialog.getAttribute("data-progression-state");
  }
  findings.held_state = state;
  assert.equal(state, "clinical_review_required", `held job rendered as ${state}`);
  assert.equal(await page.getByRole("heading", { name: /Clinical context needs reconciliation/ }).count(), 0, "reconciliation heading still rendered");
  assert.equal(await page.getByRole("button", { name: /Resume evidence-grounded generation/ }).count(), 0, "resume button still rendered");
  const back = page.getByRole("button", { name: "Back to the case" });
  await back.waitFor({ state: "visible", timeout: 20_000 });
  findings.held_text = (await dialog.innerText()).slice(0, 1200);
  await page.screenshot({ path: `${OUT}/live-held-in-progression.png`, fullPage: true });
  await back.click();
  const heldPatient = String(held.patient_id);
  await page.waitForURL((u) => u.pathname.endsWith("/dashboard/composer") && u.searchParams.get("patient_id") === heldPatient, { timeout: 30_000 });
  findings.back_url = page.url();
  /* No  here. Playwright serialises a regex into its selector string, where
      is the backspace character, not a word boundary: /ID 187/ matched 0
     elements on the live page while /ID 187/ matched 3. A negative lookahead
     does the same job and survives the round trip. */
  await page.getByText(new RegExp(`ID ${heldPatient}(?![0-9])`)).first().waitFor({ state: "visible", timeout: 60_000 });
  await page.screenshot({ path: `${OUT}/live-back-to-case.png`, fullPage: true });

  // ── Screen 3 for a produced plan: opens directly as the plan ──
  await page.goto(`${APP}/dashboard/composer?job_id=${plan.job_id}`, { waitUntil: "domcontentloaded" });
  await page.locator(".plan-doc, .plan-phase-name").first().waitFor({ state: "attached", timeout: 90_000 });
  assert.equal(await page.locator('[data-screen="progress"]').count(), 0, "a produced plan still shows the progression");
  const text = await page.evaluate(() => document.body.textContent ?? "");
  findings.plan_has_safety_alerts_heading = text.includes("Safety alerts for this patient");
  findings.plan_has_instructions_label = text.includes("How to perform");
  findings.plan_has_stop_pain_label = text.includes("Stop if pain exceeds");
  findings.plan_has_monitor_frequency_label = text.includes("How often");
  await page.screenshot({ path: `${OUT}/live-generated-plan.png`, fullPage: false });
  findings.result = "PASS";
} catch (error) {
  findings.result = "FAIL";
  findings.error = String(error?.message ?? error);
} finally {
  writeFileSync(`${OUT}/live-three-screen-findings.json`, JSON.stringify(findings, null, 2));
  console.log(JSON.stringify(findings, null, 2));
  await browser.close();
}
process.exit(findings.result === "PASS" ? 0 : 1);
