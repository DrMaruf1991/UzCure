// THE LAST MILE, RUN AGAINST THE DEPLOYED SYSTEM.
//
// The completion gate asks for one thing this repository could not previously
// prove: that the plan the PATIENT receives is the plan the DOCTOR approved.
// Everything before it — generation, verification, layout — is worth nothing if
// the last hop rewrites the prescription.
//
//   node .probe/approval-to-patient.mjs <apiOrigin> [--generate] [--lang=uz] [--yes-production]
//
// It runs the whole loop as the two real users do:
//
//   doctor door  -> read the draft for the workspace patient
//                -> answer every safety finding and every media question
//                -> approve and activate at the exact revision it read
//   patient door -> read /plans/my/current, which is what the patient app shows
//                -> compare, field by field, against what was approved
//
// Progressive disclosure is respected: a patient sees phases up to the plan's
// current visibility phase, so the comparison covers the visible phases and
// asserts the count matches the activation receipt rather than demanding the
// whole document at once.
//
// It changes state, so it is a STAGING probe. It refuses production unless told
// twice.
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { installNodeBarrier } from "./lib/production-barrier.mjs";

// Production network barrier (scripts/lib/production-barrier.mjs): Node network
// calls and the Chrome launched below cannot reach uzcure.com outside UZCURE_LIVE_READ=1.
installNodeBarrier();

const args = process.argv.slice(2);
const api = args[0];
const generate = args.includes("--generate");
const lang = (args.find((a) => a.startsWith("--lang=")) || "--lang=uz").split("=")[1];
if (!api) {
  console.log("usage: node .probe/approval-to-patient.mjs <apiOrigin> [--generate] [--lang=uz]");
  process.exit(2);
}
if (api.includes("api.uzcure.com") && !args.includes("--yes-production")) {
  console.log("REFUSED: this probe approves and delivers a real plan. Pass --yes-production to mean it.");
  process.exit(2);
}

const doorFor = async (role) => {
  const res = await fetch(`${api}/api/auth/workspace-access`, {
    method: "POST",
    headers: { Origin: "https://uzcure.com", "Content-Type": "application/json" },
    body: JSON.stringify({ role }),
  });
  const raw = (res.headers.get("set-cookie") || "").split(/,(?=\s*mr_)/).map((c) => c.split(";")[0].trim());
  const cookie = raw.join("; ");
  const csrf = (raw.find((c) => c.startsWith("mr_csrf=")) || "").split("=").slice(1).join("=");
  return {
    read: { Cookie: cookie, Origin: "https://uzcure.com" },
    write: { Cookie: cookie, Origin: "https://uzcure.com", "Content-Type": "application/json", "X-CSRF-Token": csrf },
  };
};

const fails = [];
const note = (ok, line) => { console.log(`${ok ? "PASS" : "FAIL"} ${line}`); if (!ok) fails.push(line); };
const done = (n) => {
  mkdirSync(".probe/audit", { recursive: true });
  writeFileSync(".probe/audit/approval-to-patient.json", JSON.stringify({ api, at: new Date().toISOString(), fails }, null, 1));
  console.log(`\nCHECKED ${n}  FAILED ${fails.length}`);
  process.exit(fails.length ? 1 : 0);
};

const health = await (await fetch(`${api}/health`)).json();
console.log(`BACKEND ${health.build}`);

// Who the patient app will be. The comparison is only meaningful if the plan
// was approved for the patient whose session reads it back.
const patient = await doorFor("patient");
const whoami = await (await fetch(`${api}/api/patients/me`, { headers: patient.read })).json();
const patientId = whoami.id;
console.log(`PATIENT record ${patientId} (user ${whoami.user_id}, ${whoami.primary_language})`);

const doctor = await doorFor("doctor");

// 1. a draft for that patient
let job = null;
const list = await (await fetch(`${api}/api/plans/jobs?limit=60`, { headers: doctor.read })).json();
const existing = (list.items || []).find((j) => j.status === "succeeded" && j.patient_id === patientId);
if (existing) {
  job = await (await fetch(`${api}/api/plans/jobs/${existing.job_id}`, { headers: doctor.read })).json();
} else if (generate) {
  const caseText = [
    "Rehabilitation referral. Male patient, 61 years old, retired factory foreman.",
    "Ischaemic stroke in the left middle cerebral artery territory, confirmed on CT and MRI, day 11.",
    "Right-sided weakness: shoulder abduction 3/5, grip 3/5, hip flexion 4/5, ankle dorsiflexion 3/5.",
    "Walks 50 m indoors with a single-point stick and close supervision; two near-falls on turning.",
    "Mild expressive dysphasia. Blood pressure 148/86. No current seizure. Swallow assessed and safe.",
    "Lives on a second floor with twenty-two steps and no lift. Wife present during the day.",
    "Medication: aspirin, atorvastatin, amlodipine, metformin. No anticoagulant.",
    "Goal: independent indoor walking and stair negotiation with a rail.",
  ].join(" ");
  const created = await fetch(`${api}/api/plans/jobs`, {
    method: "POST", headers: { ...doctor.write, "Idempotency-Key": `last-mile-${Date.now()}` },
    body: JSON.stringify({ patient_id: patientId, case_history_text: caseText, output_language: lang }),
  });
  const body = await created.json().catch(() => ({}));
  note(created.ok, `enqueue for patient ${patientId}: ${created.status} ${created.ok ? body.job_id : JSON.stringify(body).slice(0, 200)}`);
  if (!created.ok) done(1);
  console.log(`GENERATING ${body.job_id} (${lang})`);
  for (let i = 0; i < 180; i += 1) {
    await new Promise((r) => setTimeout(r, 5000));
    try {
      job = await (await fetch(`${api}/api/plans/jobs/${body.job_id}`, { headers: doctor.read, signal: AbortSignal.timeout(30000) })).json();
    } catch { continue; }
    if (["succeeded", "failed", "needs_clinician_input", "cancelled"].includes(job.status)) break;
  }
  note(job?.status === "succeeded", `generation for the patient's own record: ${job?.status} ${job?.error_code || ""}`);
  if (job?.status !== "succeeded") done(2);
} else {
  console.log(`FAIL no succeeded job for patient ${patientId}; pass --generate to make one`);
  process.exit(1);
}

const draft = job.result || {};
const meta = draft.__meta || {};
console.log(`JOB ${job.job_id.slice(0, 8)} status=${job.status} lang=${job.output_language} edits=${job.edit_count}`);

// 2. answer everything the server asks a doctor to answer. The findings a
// doctor disposes of ARE the plan's safety alerts: the server annotates each
// with a content-derived `finding_id` on read (domain/findings.py).
const findings = (draft.safety_alerts || []).filter((f) => f && f.finding_id);
const mediaQuestions = (meta.safety?.media_bindings || [])
  .filter((b) => String(b.media_state) === "DOCTOR_MAY_ADD")
  .map((b) => String(b.claim_path));
console.log(`REVIEW findings=${findings.length} media questions=${mediaQuestions.length}`);

const approved = await fetch(`${api}/api/plans/jobs/${job.job_id}/approve-activate`, {
  method: "POST", headers: doctor.write,
  body: JSON.stringify({
    note: "Approved by the deployed-system last-mile probe.",
    finding_dispositions: findings.map((f) => ({ finding_id: String(f.finding_id), disposition: "acknowledged" })),
    critical_safety_acknowledged: true,
    media_accepted_without_video: mediaQuestions,
    expected_patient_id: job.patient_id,
    expected_edit_count: job.edit_count ?? 0,
  }),
});
const approval = await approved.json().catch(() => ({}));
note(approved.ok, `approve-activate: ${approved.status} ${approved.ok ? `plan_id=${approval.plan_id} v${approval.version_number} ${approval.status}` : JSON.stringify(approval).slice(0, 400)}`);
if (!approved.ok) done(3);

note(approval.reviewed_edit_count === approval.activated_edit_count,
  `the revision approved is the revision activated: reviewed=${approval.reviewed_edit_count} activated=${approval.activated_edit_count}`);
note(approval.patient_id === patientId, `approved for the patient whose app will read it: ${approval.patient_id}`);
note(approval.output_language === job.output_language, `the delivered language is the requested one: ${approval.output_language}`);

// 3. what the patient's own session receives
const mine = await fetch(`${api}/api/plans/my/current`, { headers: patient.read });
const received = await mine.json().catch(() => ({}));
note(mine.ok && received.plan, `the patient's app has a plan: ${mine.status} ${received.status || ""}`);
if (!mine.ok || !received.plan) done(6);
const plan = received.plan;
note(String(plan.plan_id ?? plan.id) === String(approval.plan_id),
  `the patient's plan is the one just approved: ${plan.plan_id ?? plan.id} vs ${approval.plan_id}`);

// 4. the comparison the gate is about. A patient sees phases up to the plan's
// visibility phase, so compare those and hold the count to the receipt.
const rows = (phases) => (phases || []).flatMap((ph, i) =>
  (ph.exercises || []).map((e, j) => ({
    at: `phases.${i}.exercises.${j}`,
    name: String(e.name ?? ""),
    sets: e.sets ?? null, reps: e.reps ?? null,
    frequency: String(e.frequency ?? ""), intensity: String(e.intensity ?? ""),
    video: String(e.video_url ?? ""),
  })));
// PROGRESSIVE DISCLOSURE, AS THE SERVER ACTUALLY IMPLEMENTS IT. Every phase is
// returned; the ones above the patient's current phase come back as a LOCKED
// placeholder — `locked: true`, a title, no exercises (plans.py
// `_patient_visible_phases`). So the assertion is not a count: it is that the
// released phases carry their content and the unreleased ones carry none.
const current = Number(plan.current_phase_number || 1);
const released = (plan.phases || []).filter((ph) => !ph.locked);
const locked = (plan.phases || []).filter((ph) => ph.locked);
note((plan.phases || []).length === (draft.phases || []).length,
  `every approved phase is represented: ${(plan.phases || []).length} of ${(draft.phases || []).length}`);
note(released.length === Math.min(current, (draft.phases || []).length),
  `the patient may act on phases up to their current one: ${released.length} unlocked, current is ${current}`);
note(locked.every((ph) => !(ph.exercises || []).length),
  "an unreleased phase carries no exercises");

const approvedRows = rows((draft.phases || []).slice(0, released.length));
const receivedRows = rows(released);
note(receivedRows.length === approvedRows.length,
  `every exercise of the released phases arrived: approved ${approvedRows.length}, received ${receivedRows.length}`);
for (const [i, want] of approvedRows.entries()) {
  const got = receivedRows[i];
  if (!got) { note(false, `${want.at} never reached the patient`); continue; }
  const diffs = Object.keys(want).filter((k) => k !== "at" && String(want[k]) !== String(got[k]));
  note(diffs.length === 0, `${want.at} "${want.name.slice(0, 42)}" arrived unchanged${diffs.length ? ` — differs in ${diffs.map((k) => `${k}: "${want[k]}" -> "${got[k]}"`).join("; ")}` : ""}`);
}

const flat = (v) => (v || []).map((x) => (typeof x === "string" ? x : JSON.stringify(x)));
for (const [approvedKey, patientKey] of [["reassessment", "reassessment"], ["uncertainty", "uncertainty"], ["omitted_sections", "omitted_sections"]]) {
  const asList = (v) => (Array.isArray(v) ? v : v == null || v === "" ? [] : [v]);
  const want = flat(asList(draft[approvedKey])), got = flat(asList(plan[patientKey]));
  if (!want.length && !got.length) continue;
  note(JSON.stringify(want) === JSON.stringify(got),
    `${approvedKey} reached the patient unchanged as ${patientKey} (${want.length} approved, ${got.length} received)`);
}

// The fields the plan no longer has (src/lib/retired-plan-fields.json) and the
// readiness check the activation no longer waits on reach neither side.
const retired = JSON.parse(readFileSync(new URL("../src/lib/retired-plan-fields.json", import.meta.url), "utf8"));
const patientRetired = [...retired, "start_readiness_criteria", "readiness_check_completed", "readiness_check_passed"];
note(retired.every((key) => !(key in draft)), `the doctor's draft carries none of ${retired.join(", ")}`);
note(patientRetired.every((key) => !(key in plan)), `the patient's plan carries none of ${patientRetired.join(", ")}`);

done(8 + approvedRows.length + 3 + 2);
