import { installNodeBarrier } from "./lib/production-barrier.mjs";

// Production network barrier (scripts/lib/production-barrier.mjs): Node network
// calls and the Chrome launched below cannot reach uzcure.com outside UZCURE_LIVE_READ=1.
installNodeBarrier();
// EVERY RUN IS ASSERTED ON, NOT READ BY EYE.
//
// Every defect found in the generation layer up to 2026-09-07 was found by
// somebody opening a job payload and noticing something. That is luck, and luck
// does not scale: the runs nobody opens are the ones with the defects nobody
// has found.
//
// The pipeline now states its own condition on every request — physical call
// accounting, per-segment seconds, the gate decisions, the catalogue request
// and the pool it returned, the finding kinds, the withheld paths, the media
// bindings, and (for an ending that produced no plan) the run's self-report.
// This walks the deployed system's recent jobs and ASSERTS on all of it.
//
//   node scripts/check-every-run-states-its-condition.mjs <apiOrigin> [limit]
//
// Read-only: it creates no jobs and costs nothing but time. Non-zero exit when
// any run fails any invariant (with the job id and the exact violation), when
// a run could not be fully asserted, or when there was no run to check.
const [api, limitArg = "25"] = process.argv.slice(2);
if (!api) {
  console.log("usage: node scripts/check-every-run-states-its-condition.mjs <apiOrigin> [limit]");
  process.exit(2);
}
const limit = Number(limitArg);

const LAYERS = new Set([
  "assess_patient_context",
  "author_grounded_rehabilitation_plan",
  "verify_complete_artifact",
]);
// Physical operations that belong to a layer without being one. A key here that
// is neither a layer nor a named operation is a fourth reasoning stage.
const OPERATIONS = new Set([
  "repair_rejected_artifact_paths",
  "source_quote_recovery",
  "missing_evidence_queries_recovery",
]);
// The call contract (C1, C2) as the backend's generation_condition.py states it:
// one physical call per layer, at most MAX_VERIFICATION_BATCHES (2) verification
// calls plus MAX_BOUNDED_REPAIRS (1) repair, which physical_call_accounting
// counts under verification, and dispatch_budget.MAX_PHYSICAL_CALLS_PER_JOB in all.
const CALL_ALLOWANCE = {
  assess_patient_context: 1,
  author_grounded_rehabilitation_plan: 1,
  verify_complete_artifact: 3,
};
const CALL_CAP = 6;
const TERMINAL = new Set(["succeeded", "failed", "needs_clinician_input", "cancelled", "approved", "rejected", "delivered"]);

const door = await fetch(`${api}/api/auth/workspace-access`, {
  method: "POST",
  headers: { Origin: "https://uzcure.com", "Content-Type": "application/json" },
  body: JSON.stringify({ role: "doctor" }),
});
const cookie = (door.headers.get("set-cookie") || "").split(/,(?=\s*mr_)/).map((c) => c.split(";")[0].trim()).join("; ");
const head = { Cookie: cookie, Origin: "https://uzcure.com" };
const health = await (await fetch(`${api}/health`)).json();
console.log(`BACKEND ${health.build}\n`);

const list = await (await fetch(`${api}/api/plans/jobs?limit=${limit}`, { headers: head })).json();
const violations = [];
const notAsserted = [];
let checked = 0;

for (const item of list.items || []) {
  if (!TERMINAL.has(item.status)) continue;
  const job = await (await fetch(`${api}/api/plans/jobs/${item.job_id}`, { headers: head })).json();
  const id = job.job_id.slice(0, 8);
  const result = job.result || {};
  const meta = result.__meta || {};
  const s = meta.safety || {};
  const bad = [];
  const say = (ok, why) => { if (!ok) bad.push(why); };
  checked += 1;

  const produced = job.status === "succeeded" || Array.isArray(result.phases);

  // 1. THREE LOGICAL LAYERS, AND NOTHING ELSE REASONS.
  if (produced && s.routing) {
    for (const [key, row] of Object.entries(s.routing)) {
      // `routing` also carries non-call annotations (complexity_class,
      // budget_drivers). A CALL row is one that counts calls.
      if (!row || typeof row !== "object" || Array.isArray(row) || row.calls === undefined) continue;
      say(LAYERS.has(key) || OPERATIONS.has(key), `a provider call outside the three layers: "${key}"`);
      say(!row.layer || LAYERS.has(row.layer), `"${key}" claims layer "${row.layer}"`);
    }
    say((s.logical_layers || []).every((l) => LAYERS.has(l)), `logical layers: ${JSON.stringify(s.logical_layers)}`);
  }

  // 2. THE ACCOUNTING IS COMPLETE, or it is not accounting.
  const acc = s.physical_call_accounting;
  if (produced && acc) {
    say(acc.unknown_usage_calls === 0, `${acc.unknown_usage_calls} calls of unknown cost`);
    say(acc.cost_is_partial === false, "the cost is partial");
    const perStage = Object.values(acc.per_stage || {}).reduce((a, b) => a + b, 0);
    say(perStage === acc.physical_calls, `per-stage calls ${perStage} != physical_calls ${acc.physical_calls}`);
  }

  // 2b. EVERY PHYSICAL CALL IS A LAYER'S, WITHIN THE CONTRACT. P1-T15 deleted
  //     `safety.call_budget`; generation_condition.py is the one call view now,
  //     and no route returns it, so its rules (CALL_ALLOWANCE) are applied to the
  //     accounting this run recorded. One execution lies inside one episode, so
  //     a doctor's retry is never counted against it.
  //     The accounting counts repair calls under verification, so the two
  //     generation_condition rules it merges (at most two verification batches,
  //     one bounded repair) are read from the routing rows, which keep the split.
  //     A produced run with no accounting (an older build, a replay with no
  //     ledger) is NOT ASSERTED, and the script fails rather than read it as a pass.
  if (produced && acc?.per_stage) {
    for (const [stage, calls] of Object.entries(acc.per_stage)) {
      const allowed = CALL_ALLOWANCE[stage];
      say(allowed !== undefined, `${calls} physical call(s) no layer owns: "${stage}"`);
      say(allowed === undefined || calls <= allowed, `"${stage}" made ${calls} physical calls; the contract allows ${allowed}`);
    }
    say(acc.physical_calls <= CALL_CAP, `${acc.physical_calls} physical calls; the cap is ${CALL_CAP}`);
    say((s.routing?.repair_rejected_artifact_paths?.calls ?? 0) <= 1, "more than one bounded repair");
    say((s.routing?.verify_complete_artifact?.calls ?? 0) <= 2, "more than two verification batches");
  } else if (produced) {
    notAsserted.push(`${id}: not asserted: this run's record carries no call accounting`);
  }

  // 3. EVERY SECOND IS ACCOUNTED FOR. An unnamed remainder that grows is a
  //    segment nobody is timing.
  const seg = s.segment_seconds;
  if (produced && seg && s.wall_seconds) {
    const sum = Object.values(seg).reduce((a, b) => a + b, 0);
    say(Math.abs(sum - s.wall_seconds) < 1.5, `segments sum to ${sum.toFixed(1)}s, wall is ${s.wall_seconds}s`);
    const rest = seg.unattributed ?? 0;
    say(rest <= Math.max(10, s.wall_seconds * 0.1), `${rest.toFixed(1)}s of ${s.wall_seconds}s is unattributed`);
  }

  // 4. THE SECOND VERIFICATION READS WHAT CHANGED, not the whole artifact.
  const recheck = (s.gates || []).find((g) => g.gate === "recheck");
  if (recheck) {
    const claims = (result.verdicts || []).length || (s.repaired_paths || []).length;
    const repaired = (s.repaired_paths || []).length;
    say(recheck.rechecked >= repaired, `recheck read ${recheck.rechecked} claims but ${repaired} were repaired`);
    if (claims && repaired && repaired < claims) {
      say(recheck.rechecked < claims, `recheck re-adjudicated all ${claims} claims for ${repaired} repairs`);
    }
  }

  // 5. THE CATALOGUE REQUEST AND ITS ANSWER ARE ON THE RECORD.
  if (produced) {
    const targeting = s.registry_targeting;
    if (targeting === undefined) {
      // Recorded from build dd33d60 onward. An older job cannot be asserted on,
      // and saying so is not the same as passing it.
      notAsserted.push(`${id}: no catalogue record (older build)`);
    } else {
      say(Object.keys(targeting).length > 0, "the catalogue request is recorded but empty");
      if (s.registry_offered != null && Array.isArray(s.registry_pool_ids)) {
        say(s.registry_pool_ids.length === Math.min(s.registry_offered, 80),
          `pool records ${s.registry_pool_ids.length} ids for ${s.registry_offered} offered`);
      }
    }
  }

  // 6. EVERY EXERCISE CAME FROM THE POOL, OR IS DISCLOSED AS AUTHORED.
  const pool = new Set(s.registry_pool_ids || []);
  const authored = new Set(s.model_authored_exercises || []);
  for (const row of meta.exercise_provenance || []) {
    if (row.origin === "registry") {
      say(!pool.size || pool.has(row.exercise_id),
        `"${String(row.name).slice(0, 32)}" claims registry id ${row.exercise_id}, which the catalogue never offered`);
    } else {
      say(authored.size > 0 || row.ai_suggested === true,
        `"${String(row.name).slice(0, 32)}" is not from the catalogue and is not disclosed as authored`);
    }
  }

  // 7. A SECTION VERIFICATION REFUSED IS ACTUALLY ABSENT.
  //
  // Not every withheld path empties its section, and the difference is the
  // point. An `admission:` reason means the AUTHOR's statement about that path
  // was not admitted; the server still puts its own question about that plan
  // leaf to the verifier, and content the verifier then supports stays
  // (candidate_pipeline.py, "Admission refusals ... do not by themselves remove
  // a plan leaf"). Only a path withheld by VERIFICATION must be gone.
  const reasons = s.withheld_reasons || {};
  for (const path of s.withheld_paths || []) {
    if (String(path).includes(".")) continue;
    if (String(reasons[path] || "").startsWith("admission:")) continue;
    const value = result[path];
    const empty = value == null || value === "" || (Array.isArray(value) && value.length === 0);
    say(empty, `"${path}" was refused by verification and is still in the plan`);
  }

  // 8. A BINDING THAT PROMISED NO VIDEO DID NOT DELIVER ONE, AND VICE VERSA.
  for (const b of s.media_bindings || []) {
    const m = String(b.claim_path).match(/^phases\.(\d+)\.exercises\.(\d+)$/);
    if (!m) continue;
    const ex = ((result.phases || [])[Number(m[1])] || {}).exercises?.[Number(m[2])];
    if (!ex) continue;
    const has = Boolean(String(ex.video_url || "").trim());
    say(Boolean(b.video) === has, `${b.claim_path}: binding says video=${b.video ? "yes" : "no"}, plan says ${has ? "yes" : "no"}`);
  }

  // 9. EVERY ENDING SAYS WHAT HAPPENED TO IT.
  if (!produced && (job.status === "failed" || job.status === "needs_clinician_input")) {
    say(job.self_report != null, `a ${job.status} run states nothing about its own condition`);
    if (job.self_report) {
      say(Boolean(job.self_report.reached_stage), "the self-report does not name the stage it reached");
    }
  }

  // 10. THE RUN'S OWN LANGUAGE CHECK PASSED, or names what it found.
  if (meta.self_check && meta.self_check.ok === false) {
    say(false, `self_check: ${JSON.stringify(meta.self_check.violations).slice(0, 180)}`);
  }

  const label = `${id} ${String(job.output_language || "?").padEnd(8)} ${String(job.status).padEnd(22)}`;
  if (bad.length) {
    violations.push({ job: job.job_id, status: job.status, bad });
    console.log(`FAIL ${label} ${bad.length} violation(s)`);
    for (const line of bad) console.log(`       - ${line}`);
  } else {
    console.log(`${notAsserted.some((line) => line.startsWith(`${id}:`)) ? "part" : "pass"} ${label}`);
  }
}

// A check that could not run is not a pass: an unasserted run fails the script.
const unasserted = new Set(notAsserted.map((line) => line.split(":")[0])).size;
if (notAsserted.length) console.log(`\nNOT ASSERTED (${notAsserted.length})\n  ${notAsserted.join("\n  ")}`);
console.log(`\nRUNS CHECKED ${checked}  RUNS WITH VIOLATIONS ${violations.length}  RUNS NOT FULLY ASSERTED ${unasserted}`);
// An empty window asserted nothing, so it is not a pass either.
if (!checked) console.log("NO RUN TO CHECK: nothing was asserted");
process.exit(violations.length || unasserted || !checked ? 1 : 0);
