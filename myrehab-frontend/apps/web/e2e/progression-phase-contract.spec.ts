/**
 * The three-phase progression contract, checked against the servers that feed it.
 *
 * PURE LOGIC. No page, no browser, no network, no generation. Every assertion
 * is computed from the frontend's own exported model, from the four locale
 * bundles, and from the backend source files read off disk — so a step added
 * on either pipeline fails here, in the frontend suite, at the moment the
 * backend changes.
 *
 * Run:
 *   PLAYWRIGHT_BASE_URL=http://127.0.0.1:1 npx playwright test \
 *     --project=large-desktop e2e/progression-phase-contract.spec.ts
 * (the base URL is never fetched; setting it only suppresses the webServer.)
 *
 * WHAT IT PINS
 *   * three phases, in the owner's order, named in four languages;
 *   * every step the server's C3 vocabulary declares is placed — as the phase
 *     the server puts it in, or as lifecycle — and a step this build has never
 *     heard of is neither and says so;
 *   * the phase count never retreats across the pipeline's real call order;
 *   * typed terminal outcomes, and which record shape produces each;
 *   * a hold renders the reason and the evidence the API actually carries;
 *   * the phase states are the server's `phases` and nothing else: a record
 *     without them states no phase (FE-8 removed the progress_step inference).
 */
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";

import { expect, test } from "@playwright/test";

import {
  buildProgressionView,
  CANDIDATE_PHASE_OF_STEP,
  placeStep,
  PROGRESSION_PHASES,
  runningPhase,
  SERVER_STATE,
} from "../src/components/uz/progression-phases";
import {
  escalationReasonCopy,
  heldEvidence,
  resolveOutcome,
  stopReason,
  stopReasonCopy,
} from "../src/components/uz/progression-outcome";
import { JOB_STATUSES, PROGRESS_STEPS } from "../src/lib/job-contract";
import { serverPhases } from "./support/server-phases";

const HERE = __dirname;
const WEB = path.resolve(HERE, "..");
/* THE SERVER THIS SCREEN TALKS TO IS THE V2 ENGINE. These checks read the
   engine's own source, so they must read the engine that is deployed: they
   read myrehab-backend (6a240767) until 2026-10-05, and v2 had by then added
   `waiting_for_ai_service` and six clinical steps the frontend had never been
   told about, with every check here green. UZCURE_ENGINE_V2_DIR overrides the
   sibling checkout. */
const BACKEND = path.resolve(process.env.UZCURE_ENGINE_V2_DIR ?? path.resolve(WEB, "../../../rehab-generation-engine-v2"));
const VOCAB = path.join(BACKEND, "app/features/plan_generation/domain/progress_steps.py");
const JOB_MODEL = path.join(BACKEND, "app/models/plan_generation_job.py");
const CANDIDATE = path.join(
  BACKEND,
  "app/features/plan_generation/application/candidate_pipeline.py",
);
const LAYERS = path.join(BACKEND, "app/features/plan_generation/application/llm_functions.py");
const FAILURE_POLICY = path.join(BACKEND, "app/features/plan_generation/policy/failure_policy.py");
const LOCALES = ["en", "ru", "uz", "uz-Cyrl"] as const;

function localeBundle(tag: string): Record<string, string> {
  return JSON.parse(readFileSync(path.join(WEB, "src/locales", `${tag}.json`), "utf-8"));
}

/** C3: every value `progress_step` may hold (progress_steps.py PROGRESS_STEPS),
    and the phase the server puts each one in (`_STEP_PHASE`; a step it does not
    list belongs to no phase). */
function c3Vocabulary(): { steps: string[]; phaseOf: Record<string, string> } {
  /* Read by Python, not by splitting the source at the first ")": v2's tuple
     carries a comment with parentheses ("(jobs/ai_service_wait, decision
     D-1)"), and the split stopped there, returning ["queued",
     "waiting_for_capacity"] as the whole vocabulary. progress_steps.py
     imports only typing, so the module itself is loaded. */
  const script = [
    "import importlib.util, json, sys",
    "spec = importlib.util.spec_from_file_location('progress_steps', sys.argv[1])",
    "mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)",
    "print(json.dumps({'steps': list(mod.PROGRESS_STEPS), 'phaseOf': dict(mod._STEP_PHASE)}))",
  ].join("\n");
  return JSON.parse(execFileSync("python", ["-c", script, VOCAB], { encoding: "utf-8" }));
}

/** The four step names the three-layer pipeline reports, in run order. */
function candidateCallOrder(): string[] {
  const pipeline = readFileSync(CANDIDATE, "utf-8");
  const enums = readFileSync(LAYERS, "utf-8");
  const enumValues = (name: string) => new Map(
    [...enums.split(`class ${name}(str, Enum):`)[1].split(/\nclass /)[0].matchAll(/^\s+([A-Z_]+) = "([a-z_]+)"$/gm)].map((m) => [m[1], m[2]]),
  );
  const values = { LLMFunction: enumValues("LLMFunction"), LayerOperation: enumValues("LayerOperation") };
  return [...pipeline.matchAll(/await report\((?:"([a-z_]+)"|(LLMFunction|LayerOperation)\.([A-Z_]+)\.value)\)/g)].map(
    (match) => match[1] ?? values[match[2] as keyof typeof values].get(match[3]) ?? "",
  );
}

/** The hold reasons the three-layer pipeline can put after `CANDIDATE_HELD:`. */
function candidateFailureKinds(): string[] {
  const src = readFileSync(FAILURE_POLICY, "utf-8");
  const block = src.split("class FailureKind(str, Enum):")[1].split("\n\n\n")[0];
  const kinds = [...block.matchAll(/^\s+[A-Z_]+ = "([a-z_]+)"$/gm)].map((m) => m[1]);
  const held = new Set(
    [...src.matchAll(/FailureKind\.([A-Z_]+): "HOLD"/g)].map((m) => m[1].toLowerCase()),
  );
  return kinds.filter((kind) => held.has(kind));
}

/** A record as GET /plans/jobs/{id} returns it: the server's three phases
    (`phases_for`) always beside the step and status. */
function job(fields: { status?: string; progress_step?: string } & Record<string, unknown>) {
  const record = { status: "running", progress_step: "", ...fields };
  return { ...record, phases: serverPhases(record.progress_step, record.status) };
}

/** A module-level tuple the server declares, read by Python's own parser from
    the source (no import, so the model's database dependencies never load):
    `PROGRESS_STEPS` in domain/progress_steps.py, `JOB_STATUSES` in
    models/plan_generation_job.py. */
function serverTuple(file: string, name: string): string[] {
  const script = [
    "import ast, json, sys",
    "tree = ast.parse(open(sys.argv[1], encoding='utf-8').read())",
    "for node in tree.body:",
    "    targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []",
    "    if any(isinstance(t, ast.Name) and t.id == sys.argv[2] for t in targets):",
    "        print(json.dumps(list(ast.literal_eval(node.value)))); sys.exit(0)",
    "sys.exit('not declared: ' + sys.argv[2])",
  ].join("\n");
  return JSON.parse(execFileSync("python", ["-c", script, file, name], { encoding: "utf-8" }));
}

const STATUSES = serverTuple(JOB_MODEL, "JOB_STATUSES");

/** The server's own `phases_for(step, status)` for every step and status, executed. */
function pythonPhasesFor(steps: string[]): Record<string, unknown> {
  const script = [
    "import importlib.util, json, sys",
    "spec = importlib.util.spec_from_file_location('progress_steps', sys.argv[1])",
    "mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)",
    "steps = json.loads(sys.argv[2]); statuses = json.loads(sys.argv[3])",
    "print(json.dumps({f'{s}|{t}': mod.phases_for(s, t, ()) for s in steps for t in statuses}))",
  ].join("\n");
  const out = execFileSync("python", ["-c", script, VOCAB, JSON.stringify(steps), JSON.stringify(STATUSES)], { encoding: "utf-8" });
  return JSON.parse(out);
}

test.describe("every word the v2 server can put on a job is known here", () => {
  /* ROOT OF THE waiting_for_ai_service DEFECT. The step and status lists in
     lib/job-contract.ts were copied by hand from the old backend, so the v2
     engine's new lifecycle step (jobs/ai_service_wait.py: a provider outage
     sends the job back to `queued` with this step, and it resumes on its own)
     rendered as a step this build "cannot name". These read the engine's own
     declarations; a word it adds and this build lacks turns this red. */
  test("the frontend's progress steps are the server's PROGRESS_STEPS, in the server's order", () => {
    const server = serverTuple(VOCAB, "PROGRESS_STEPS");
    expect(server).toContain("waiting_for_ai_service");
    expect({ missing: server.filter((step) => !(PROGRESS_STEPS as readonly string[]).includes(step)) }).toEqual({ missing: [] });
    expect([...PROGRESS_STEPS]).toEqual(server);
  });

  test("the frontend's job statuses are the server's JOB_STATUSES", () => {
    const server = serverTuple(JOB_MODEL, "JOB_STATUSES");
    expect({ missing: server.filter((status) => !(JOB_STATUSES as readonly string[]).includes(status)) }).toEqual({ missing: [] });
    expect([...JOB_STATUSES].sort()).toEqual([...server].sort());
  });

  test("no server step is a step this build cannot place", () => {
    const unknown = serverTuple(VOCAB, "PROGRESS_STEPS").filter((step) => placeStep(step).kind === "unknown");
    expect(unknown).toEqual([]);
  });

  test("incomplete presentations are lifecycle, without inventing a clinical phase or count", () => {
    const placement = placeStep("presentations_incomplete");
    expect(placement.kind).toBe("lifecycle");
    expect(placement.phase).toBeNull();
    expect(placement.waitingForService).toBe(false);
    const view = buildProgressionView({ status: "succeeded", progress_step: "presentations_incomplete" });
    expect(view.origin).toBe("none");
    expect(view.done).toBe(0);
    expect(view.segments.every((segment) => segment.state === "pending")).toBe(true);
    expect(resolveOutcome({ status: "succeeded", outcome: "draft_incomplete" })?.id).toBe("plan_incomplete");
  });

  test("waiting for the AI service is its own lifecycle state, with its own words in four languages", () => {
    const placement = placeStep("waiting_for_ai_service");
    expect(placement.kind).toBe("lifecycle");
    expect(placement.waitingForService).toBe(true);
    expect(placement.interrupted).toBe(false);
    for (const other of serverTuple(VOCAB, "PROGRESS_STEPS").filter((step) => step !== "waiting_for_ai_service")) {
      expect(placeStep(other).waitingForService, other).toBe(false);
    }
    const keys = ["prog.waiting.title", "prog.waiting.body", "prog.line.waiting", "prog.badge.waiting"];
    const bundles = LOCALES.map((tag) => localeBundle(tag));
    for (const key of keys) {
      const said = bundles.map((bundle) => bundle[key]);
      expect(said.every((text) => typeof text === "string" && text.trim().length > 0), key).toBe(true);
      expect(new Set(said).size, `${key} is translated, not copied`).toBe(4);
    }
    /* Truthful: no percentage and no ETA (the API publishes no next-attempt
       time on the job read), and it says the run resumes by itself and keeps
       what it finished. */
    const en = localeBundle("en");
    expect(en["prog.waiting.body"]).toMatch(/automatically/);
    expect(en["prog.waiting.body"]).toMatch(/kept/);
    for (const bundle of bundles) {
      for (const key of keys) expect(bundle[key], key).not.toMatch(/%|\d/);
    }
  });
});

test.describe("three phases, and nothing else", () => {
  test("the phases are the owner's three, in his order", () => {
    expect(PROGRESSION_PHASES.map((phase) => phase.id)).toEqual([
      "understanding",
      "constructing",
      "verifying",
    ]);
  });

  test("every phase, state, reason and evidence heading exists in all four languages", () => {
    const keys = [
      ...PROGRESSION_PHASES.map((phase) => phase.labelKey),
      "prog.dial.caption",
      "prog.subtitle",
      "prog.line.preparing",
      "prog.line.between",
      "prog.line.resuming",
      "prog.line.unplaceable",
      "prog.alsoRan",
      "prog.unreadable",
      "prog.stalled",
      "prog.resumed",
      "prog.metric.continuity",
      "prog.stoppedIn",
      "prog.stoppedUnnamed",
      "prog.unclassified",
      "prog.action.openPlan",
      "prog.action.backToCase",
      "prog.state.planReady",
      "prog.state.planReadyBody",
      "prog.state.clinicalReviewRequired",
      "prog.state.clinicalReviewRequiredBody",
      "prog.state.generationHeld",
      "prog.state.generationHeldBody",
      "prog.state.technicalFailure",
      "prog.state.technicalFailureBody",
      "prog.held.reasonHeading",
      "prog.held.reasonUnstated",
      "prog.held.evidenceHeading",
      "prog.held.noEvidence",
      "prog.held.cancelled",
      "prog.evidence.requiredInputs",
      "prog.evidence.conflicts",
      "prog.evidence.risks",
      "prog.evidence.contraindications",
      "prog.evidence.uncertainty",
      "prog.evidence.monitoring",
      "prog.evidence.progression",
    ];
    const missing: Record<string, string[]> = {};
    for (const tag of LOCALES) {
      const bundle = localeBundle(tag);
      missing[tag] = keys.filter(
        (key) => typeof bundle[key] !== "string" || !bundle[key].trim(),
      );
    }
    expect(missing).toEqual({ en: [], ru: [], uz: [], "uz-Cyrl": [] });
  });

  test("the four languages say four different things, so none is an English fallback", () => {
    const bundles = LOCALES.map((tag) => localeBundle(tag));
    for (const phase of PROGRESSION_PHASES) {
      const rendered = bundles.map((bundle) => bundle[phase.labelKey]);
      expect(new Set(rendered).size, phase.labelKey).toBe(4);
    }
    for (const key of [
      "prog.state.planReady",
      "prog.state.clinicalReviewRequired",
      "prog.state.generationHeld",
      "prog.state.technicalFailure",
    ]) {
      expect(new Set(bundles.map((bundle) => bundle[key])).size, key).toBe(4);
    }
  });
});

test.describe("the pipeline's steps are placed by one table", () => {
  test("every step the server's C3 vocabulary declares is placed where the server puts it", () => {
    // Replaces the incumbent's GENERATION_STEPS / LIFECYCLE_STEPS checks, which
    // read a vocabulary P1-T13 removed: a step the server adds and this table
    // does not place would render as "not started".
    const { steps, phaseOf } = c3Vocabulary();
    expect(steps).toContain("assess_patient_context");
    const placed = Object.fromEntries(
      steps.map((step) => {
        const placement = placeStep(step);
        return [step, placement.kind === "phase" ? placement.phase : placement.kind];
      }),
    );
    expect(placed).toEqual(Object.fromEntries(steps.map((step) => [step, phaseOf[step] ?? "lifecycle"])));
  });

  test("every step the three-layer pipeline reports is a phase, placed where the server places it", () => {
    const reported = candidateCallOrder();
    const { phaseOf } = c3Vocabulary();
    expect(reported).toContain("assess_patient_context");
    expect(reported.filter((step) => !step), "every report() call resolves to a step name").toEqual([]);
    expect(Object.fromEntries(reported.map((step) => [step, placeStep(step).phase]))).toEqual(
      Object.fromEntries(reported.map((step) => [step, phaseOf[step]])),
    );
    // The table places exactly the steps the server gives a phase: no fewer
    // (a step renders as unknown), no more (a phase the server never meant).
    expect(Object.keys(CANDIDATE_PHASE_OF_STEP).sort()).toEqual(Object.keys(phaseOf).sort());
  });

  test("a step belongs to one pipeline, and the model says which", () => {
    expect(placeStep("author_grounded_rehabilitation_plan").pipeline).toBe("candidate");
  });

  test("a step this build has never heard of is unknown, and is not 'not started'", () => {
    const placement = placeStep("triage_by_a_layer_invented_next_year");
    expect(placement.kind).toBe("unknown");
    expect(placement.phase).toBeNull();
    expect(placeStep("queued").kind).toBe("lifecycle");
    // The two are told apart, which is the whole point: rendering both as
    // "nothing has started" is the August 0/10 defect in its client form.
    const view = buildProgressionView(job({ progress_step: "a_name_from_the_future" }));
    expect(view.placement.kind).toBe("unknown");
    expect(view.segments.every((segment) => segment.state === "pending")).toBe(true);
    expect(view.unfinished).toBe(true);
  });
});

test.describe("the count is the record's, and it never retreats", () => {
  test("the three-layer pipeline's call order never lowers the phase count", () => {
    const counts = candidateCallOrder().map(
      (step) => buildProgressionView(job({ progress_step: step })).done,
    );
    // In the server's call order the count only ever rises, from nothing done
    // to two phases done while the third runs.
    expect(counts[0]).toBe(0);
    expect(counts.every((count, index) => index === 0 || count >= counts[index - 1]), JSON.stringify(counts)).toBe(true);
    expect(counts.at(-1)).toBe(2);
  });

  test("the position inside a running phase is the server's step index, never a timer", () => {
    // Every step's position inside its phase is its place among that phase's
    // steps in the server's own run order (PROGRESS_STEPS), and it moves only
    // when the server reports a new step.
    const { steps, phaseOf } = c3Vocabulary();
    for (const phase of ["understanding", "constructing", "verifying"]) {
      const inPhase = steps.filter((step) => phaseOf[step] === phase);
      inPhase.forEach((step, index) => {
        const view = buildProgressionView(job({ progress_step: step }));
        expect({ step, within: view.placement.within, of: view.placement.of }).toEqual({ step, within: index + 1, of: inPhase.length });
        expect(view.fraction).toBeCloseTo((index + 1) / inPhase.length, 5);
      });
    }
    // No phase running means no inside to be part-way through.
    expect(buildProgressionView(job({ progress_step: "queued" })).fraction).toBe(0);
  });


  test("a run in a phase shows the phases before it done and the rest pending", () => {
    const view = buildProgressionView(job({ progress_step: "verify_complete_artifact" }));
    expect(view.segments.map((segment) => segment.state)).toEqual([
      "done",
      "done",
      "running",
    ]);
    expect(view.done).toBe(2);
    expect(runningPhase(view)?.id).toBe("verifying");
  });

  test("the server's own phase list, when there is one, is what is folded", () => {
    // The payload a real recorded run puts on the wire: the three layer ids
    // `CandidateOutcome.phases()` publishes, with `physical_calls` 4 on layer
    // 3 because verification batches — still one phase.
    const wire = [
      { id: "assess_patient_context", index: 0, label_key: "generation.phase.assess_patient_context", label_default: "assess patient context", state: "done", physical_calls: 1 },
      { id: "author_grounded_rehabilitation_plan", index: 1, label_key: "generation.phase.author_grounded_rehabilitation_plan", label_default: "author grounded rehabilitation plan", state: "done", physical_calls: 1 },
      { id: "verify_complete_artifact", index: 2, label_key: "generation.phase.verify_complete_artifact", label_default: "verify complete artifact", state: "done", physical_calls: 4 },
    ];
    const view = buildProgressionView({ status: "succeeded", progress_step: "done", phases: wire });
    expect(view.origin).toBe("server_phases");
    expect(view.segments.map((segment) => segment.state)).toEqual(["done", "done", "done"]);
    expect(`${view.done}/${view.segments.length}`).toBe("3/3");
    expect(view.unfinished).toBe(false);
  });

  test("a server phase that maps onto none of the three is kept, not invented into one", () => {
    const view = buildProgressionView({
      status: "succeeded",
      progress_step: "done",
      phases: [
        { id: "assess_patient_context", index: 0, state: "done" },
        { id: "a_layer_invented_next_year", index: 1, label_default: "a layer invented next year", state: "done" },
      ],
    });
    expect(view.segments).toHaveLength(3);
    expect(view.segments.map((segment) => segment.state)).toEqual(["done", "pending", "pending"]);
    expect(view.unplaceable.map((row) => row.id)).toEqual(["a_layer_invented_next_year"]);
  });

  test("the backend-state vocabulary has ONE definition, and the phase model owns it", () => {
    /* It had two: a 14-entry map in plan-generation-dial.tsx and an identical
       one in progression-phases.ts, and only the second one ever rendered —
       the doctor's screen folds the server's rows onto the three phases before
       the dial sees them. A backend adding a state word would have been mapped
       in whichever file the next author opened, and the dial is where a dial's
       vocabulary looks like it lives. One copy now: the dial went with the
       incumbent pipeline (P1-T13), and the copy lives in the phase model. */
    expect(existsSync(path.join(WEB, "src/components/uz/plan-generation-dial.tsx"))).toBe(false);
    expect(readFileSync(path.join(WEB, "src/components/uz/progression-phases.ts"), "utf-8")).toContain("export const SERVER_STATE");
    // The two words the backend actually writes (candidate_pipeline.py:187),
    // and the refusal to guess at anything else.
    expect(SERVER_STATE.done).toBe("done");
    expect(SERVER_STATE.stopped).toBe("stopped");
    expect(SERVER_STATE.a_state_the_backend_invents_next_year).toBeUndefined();
  });

  test("an unrecognised server state is never counted as finished", () => {
    const view = buildProgressionView({
      status: "running",
      phases: [{ id: "assess_patient_context", index: 0, state: "marinating" }],
    });
    expect(view.segments[0].state).toBe("pending");
    expect(view.done).toBe(0);
  });
});

test.describe("terminal states follow the persisted clinical outcome", () => {
  test("a server-completed four-language plan with nothing flagged is ready for review", () => {
    const outcome = resolveOutcome({ status: "succeeded", outcome: "completed_four_language", verdict: "proceed", escalation_level: "routine" });
    expect(outcome?.id).toBe("plan_ready");
    expect(outcome?.tone).toBe("ready");
  });

  /* A plan that exists opens as the plan, whatever the server flagged: the
     review column lists every escalation reason. Only a run that wrote no plan
     stops before it, and says so in plain words. */
  test("a server-completed plan the server escalated remains available for review", () => {
    for (const record of [
      { status: "succeeded", escalation_level: "escalated" },
      { status: "succeeded", escalation_reasons: [{ code: "block_ddi", count: 1 }] },
      { status: "succeeded", verdict: "caution" },
    ]) {
      expect(resolveOutcome({ ...record, outcome: "completed_four_language" })?.id, JSON.stringify(record)).toBe("plan_ready");
    }
    const stopped = resolveOutcome({ status: "needs_clinician_input", verdict: "insufficient_information" });
    expect(stopped?.id).toBe("clinical_review_required");
    expect(stopped?.name.fallback).toBe("Stopped before a plan was written");
  });

  test("transport success or an incomplete current presentation cannot certify a completed plan", () => {
    for (const outcome of [undefined, null, "draft_incomplete"] as const) {
      expect(resolveOutcome({ status: "succeeded", outcome, verdict: "contraindicated" })?.id).toBe("plan_incomplete");
    }
    expect(resolveOutcome({ status: "succeeded", outcome: "stopped_technical" })?.id).toBe("technical_failure");
    expect(resolveOutcome({ status: "succeeded", outcome: "completed_four_language", generation_completion: { state: "incomplete" } })?.id).toBe("plan_incomplete");
  });

  test("a hold is a hold, whichever pipeline made it", () => {
    for (const code of [
      "SAFETY_BLOCKED",
      "SAFETY_INTERPRETATION_BLOCKED:immediate_clinical_review_required",
      "LATERALITY_MISMATCH",
      "CLAIM_EVIDENCE_BLOCKED:preassembly_claim_graph_rejected",
      "EVIDENCE_VERIFICATION_FAILED",
      "PLAN_LIMIT_EXCEEDED",
      "CANDIDATE_HELD:acute_risk_unresolved",
    ]) {
      expect(resolveOutcome({ status: "failed", error_code: code })?.id, code).toBe(
        "generation_held",
      );
    }
  });

  test("a retired consent code is not revived as a named clinical gate", () => {
    const unclassified = resolveOutcome({ status: "failed", error_code: "AI_CONSENT_MISSING" });
    expect(unclassified?.id).toBe("technical_failure");
    expect(unclassified?.unclassified).toBe(true);
    expect(unclassified?.reason?.key).toBe("prog.failure.recordedReason");
    const historicalData = resolveOutcome({ status: "failed", error_code: "AI_CONSENT_MISSING", failure_class: "data", outcome_kind: "technical" });
    expect(historicalData?.id).toBe("generation_held");
    expect(historicalData?.reason?.key).toBe("prog.failure.recordedReason");
  });

  test("the three-layer pipeline's holds carry NO failure class, and are still holds", () => {
    // `generation_episode._CODE_TO_CLASS` has no CANDIDATE_HELD entry, so the
    // server stores failure_class NULL for every hold the candidate makes.
    // Resolving on the class alone would present all of them as unexplained.
    const outcome = resolveOutcome({
      status: "failed",
      failure_class: null,
      error_code: "CANDIDATE_HELD:acute_risk_unresolved",
    });
    expect(outcome?.id).toBe("generation_held");
    expect(outcome?.unclassified).toBe(false);
  });

  test("every hold reason the three-layer pipeline can raise has its OWN words", () => {
    /* THIS TEST USED TO PASS FOR EVERY POSSIBLE INPUT.
       `stopReasonCopy` falls back to CANDIDATE_HOLD_REASONS.hold for any kind
       it does not carry, and `prog.held.policyHold` exists in all four
       bundles — so asserting "not null, and present in four languages" was
       satisfied by the fallback and would have stayed green with the reason
       table emptied. Executed to confirm it:
       stopReasonCopy('failed','CANDIDATE_HELD:a_hold_kind_the_backend_adds_next_year')
       returns prog.held.policyHold.

       So the assertion is that each kind resolves to a key of its OWN. When the
       backend adds an eighth HOLD FailureKind this goes red, instead of the
       doctor being shown "Clinical policy held this case" in place of the
       specific clinical reason the server gave. */
    const generic = stopReasonCopy("failed", "CANDIDATE_HELD:hold")!.key;
    expect(generic).toBe("prog.held.policyHold");
    // The fallback is real and is what an unknown kind gets — that is the
    // behaviour this test exists to distinguish itself from.
    expect(
      stopReasonCopy("failed", "CANDIDATE_HELD:a_hold_kind_the_backend_adds_next_year")!.key,
    ).toBe(generic);

    const kinds = candidateFailureKinds();
    expect(kinds.length, "the backend declares no HOLD kinds; the source moved").toBeGreaterThan(0);
    const bundles = LOCALES.map((tag) => localeBundle(tag));
    const fellBack: string[] = [];
    for (const kind of kinds) {
      const copy = stopReasonCopy("failed", `CANDIDATE_HELD:${kind}`);
      if (!copy || copy.key === generic) {
        fellBack.push(kind);
        continue;
      }
      for (const bundle of bundles) expect(bundle[copy.key], `${kind} ${copy.key}`).toBeTruthy();
    }
    expect(fellBack, "these hold kinds resolve to the generic policy-hold copy").toEqual([]);
  });

  test("a crash, a deadline and an isolation fault are technical failures", () => {
    for (const code of [
      "PROVIDER_RATE_LIMIT",
      "JOB_TIMEOUT",
      "LLM_TRUNCATED",
      "CONTEXT_OVERFLOW",
      "UNEXPECTED_ERROR",
      "TENANCY_VIOLATION",
    ]) {
      expect(resolveOutcome({ status: "failed", error_code: code })?.id, code).toBe(
        "technical_failure",
      );
    }
  });

  test("an isolation fault stays a technical failure when the record says data, technical", () => {
    /* The backend classes TENANCY_VIOLATION as `data` and sends outcome_kind
       "technical", retryable false. A data stop otherwise reads as a block the
       doctor can act on; this one is our isolation fault (ruling, 2026-09-13). */
    for (const code of ["TENANCY_VIOLATION", "CANDIDATE_HELD:llm_timeout"]) {
      const outcome = resolveOutcome({
        status: "failed",
        error_code: code,
        outcome_kind: "technical",
        failure_class: "data",
      });
      expect(outcome?.id, code).toBe("technical_failure");
    }
  });

  test("a stop nothing classifies is reported as unclassified, not diagnosed", () => {
    const outcome = resolveOutcome({ status: "failed", error_code: "A_CODE_FROM_NEXT_YEAR" });
    expect(outcome?.id).toBe("technical_failure");
    expect(outcome?.unclassified).toBe(true);
    expect(outcome?.reason?.key).toBe("prog.failure.recordedReason");
  });

  test("an unclassified stop does not also claim it says nothing about the patient", () => {
    /* The body carried two sentences, and the second one — "This says nothing
       about the patient." — is a claim about the CAUSE. It is earned when the
       record names the cause and the answer is our machinery. It is not earned
       in the branch that exists because nothing classified the stop: the screen
       printed it one line above "The record does not classify this stop", and
       one of the two was unearned.

       Not theoretical. `UNEXPECTED_ERROR` is absent from
       `generation_episode._CODE_TO_CLASS`, so it arrives with failure_class
       null; 8 of the 62 jobs on the local stack carry it, and every one of the
       8 crashed inside safety_interpretation, safety_evidence or evidence. And
       every hold code the backend adds outside that map lands here too. */
    const en = localeBundle("en");
    const unclassified = resolveOutcome({
      status: "failed",
      failure_class: null,
      error_code: "UNEXPECTED_ERROR",
    })!;
    expect(unclassified.unclassified).toBe(true);
    expect(unclassified.body.key).toBe("prog.state.technicalFailureBodyUnclassified");
    expect(unclassified.body.fallback).not.toContain("says nothing about the patient");
    expect(en[unclassified.body.key]).toBeTruthy();
    expect(en[unclassified.body.key]).not.toContain("says nothing about the patient");

    // Internal classification remains distinct without diagnosing the patient
    // or exposing implementation terminology in the clinician's message.
    const classified = resolveOutcome({ status: "failed", error_code: "JOB_TIMEOUT" })!;
    expect(classified.id).toBe("technical_failure");
    expect(classified.unclassified).toBe(false);
    expect(classified.body.key).toBe("prog.state.technicalFailureBody");
    expect(en[classified.body.key]).toBe("A verified plan is not available for review.");

    // Four languages, and none of them the English fallback.
    for (const tag of LOCALES) {
      const bundle = localeBundle(tag);
      expect(bundle[unclassified.body.key], tag).toBeTruthy();
      if (tag !== "en") {
        expect(bundle[unclassified.body.key], tag).not.toBe(en[unclassified.body.key]);
      }
    }
  });

  test("a cancellation is the clinician's decision and never a crash", () => {
    const outcome = resolveOutcome({ status: "cancelled", progress_step: "cancelled" });
    expect(outcome?.id).toBe("generation_held");
    expect(outcome?.reason?.key).toBe("prog.held.cancelled");
    // The record no longer says where it stopped, and the view does not pretend.
    const view = buildProgressionView(job({ status: "cancelled", progress_step: "cancelled" }));
    expect(runningPhase(view)).toBeNull();
    expect(view.done).toBe(0);
  });

  test("a running job has no outcome at all", () => {
    expect(resolveOutcome({ status: "running", progress_step: "author_grounded_rehabilitation_plan" })).toBeNull();
    expect(resolveOutcome({ status: "queued" })).toBeNull();
  });
});

test.describe("a hold shows the backend's own reason and evidence", () => {
  test("an acute hold names the acute reason, in four languages", () => {
    // Both pipelines can hold on acute instability, and each names it its own
    // way: the incumbent through the interpreter's block reason, the candidate
    // through its policy failure kind.
    const incumbent = resolveOutcome({
      status: "failed",
      failure_class: "clinical",
      error_code: "SAFETY_INTERPRETATION_BLOCKED:immediate_clinical_review_required",
    })!;
    expect(incumbent.id).toBe("generation_held");
    expect(incumbent.reason?.key).toBe("composerRefusedSafetyImmediateReview");

    const candidate = resolveOutcome({
      status: "failed",
      error_code: "CANDIDATE_HELD:acute_risk_unresolved",
    })!;
    expect(candidate.reason?.key).toBe("prog.held.acuteRiskUnresolved");
    expect(stopReason("CANDIDATE_HELD:acute_risk_unresolved")).toBe("acute_risk_unresolved");
    for (const tag of LOCALES) {
      const bundle = localeBundle(tag);
      expect(bundle[incumbent.reason!.key], tag).toBeTruthy();
      expect(bundle[candidate.reason!.key], tag).toBeTruthy();
    }
  });

  test("a run held for clinician input renders the assessment the record carries", () => {
    // The exact shape `mark_needs_clinician_input` persists and
    // GET /plans/jobs/{id} returns as `result`: the ClinicalContextNeedsInput
    // envelope merged with the full ClinicalSafetyInterpretation dump.
    const record = {
      status: "needs_clinician_input",
      progress_step: "clinical_context_review",
      verdict: "insufficient_information",
      escalation_level: "escalated",
      escalation_reasons: [{ code: "clinical_interpretation_insufficient" }],
      result: {
        artifact_type: "clinical_context_assessment",
        planning_timeframe: "unclear",
        context_as_of: null,
        generation_context_usable: false,
        interpretation_sufficient: false,
        requires_immediate_review: false,
        required_clinician_inputs: ["Current resting blood pressure before activity progression."],
        clinical_data_conflicts: ["weight 66 kg at discharge vs 60 kg in the dosing note"],
        uncertainty: ["stroke mechanism not reconciled"],
        risks: [
          {
            risk: "Falls during unsupervised gait practice",
            rationale: "Recorded orthostatic drop and no supervision at home",
            evidence_query_ids: ["q1"],
          },
        ],
        contraindications: ["No resisted loading of the operated limb"],
        monitoring_boundaries: ["Stop if systolic drops below 100 mmHg"],
        progression_boundaries: ["No stair work before wound review"],
      },
    };
    expect(resolveOutcome(record)?.id).toBe("clinical_review_required");
    const evidence = heldEvidence(record);
    expect(evidence.source).toBe("clinical_context_assessment");
    const rendered = evidence.groups.flatMap((group) => group.items);
    // Verbatim, in the server's own words — not summarised, not reworded.
    expect(rendered).toContain("Current resting blood pressure before activity progression.");
    expect(rendered).toContain("weight 66 kg at discharge vs 60 kg in the dosing note");
    expect(rendered).toContain(
      "Falls during unsupervised gait practice — Recorded orthostatic drop and no supervision at home",
    );
    expect(rendered).toContain("Stop if systolic drops below 100 mmHg");
    // The machine-facing PubMed query ids are deliberately not painted.
    expect(rendered.join(" ")).not.toContain("q1");
    expect(evidence.reasonCodes).toEqual(["clinical_interpretation_insufficient"]);
    expect(escalationReasonCopy("clinical_interpretation_insufficient")?.key).toBe(
      "composerRefusedSafetyInsufficient",
    );
  });

  test("a hold with no clinical detail on the record says so rather than implying safety", () => {
    // `mark_failed` writes no result at all — the interpretation goes to
    // `failure_trace_json`, which JobStatusResponse does not carry. So there
    // is genuinely nothing to show, and the screen must say that.
    const evidence = heldEvidence({
      status: "failed",
      error_code: "SAFETY_INTERPRETATION_BLOCKED:immediate_clinical_review_required",
      result: null,
    });
    expect(evidence.source).toBe("none");
    expect(evidence.groups).toEqual([]);
  });

  test("a stopped run still names its phase, because mark_failed keeps the step", () => {
    const view = buildProgressionView(job({ status: "failed", progress_step: "verify_complete_artifact" }));
    expect(view.segments.map((segment) => segment.state)).toEqual(["done", "done", "stopped"]);
    expect(runningPhase(view)?.id).toBe("verifying");
    expect(view.failed).toBe(true);
    // A three-layer hold in layer 1 stops in the first phase and reaches no
    // further, and the record's own step is all it takes to say so.
    // The server marks the phases after the failed one skipped (phases_for),
    // and a skipped phase is never drawn as done.
    const held = buildProgressionView(job({ status: "failed", progress_step: "assess_patient_context" }));
    expect(held.segments.map((segment) => segment.state)).toEqual([
      "stopped",
      "skipped",
      "skipped",
    ]);
    expect(held.done).toBe(0);
  });
});

test.describe("the phase states are the server's, and only the server's", () => {
  test("the fixture phases are the server's phases_for, executed, for every step and status", () => {
    const { steps } = c3Vocabulary();
    const all = [...steps, "cancelled", "clinical_context_review", "a_name_from_the_future", ""];
    const served = pythonPhasesFor(all);
    const mirrored = Object.fromEntries(
      all.flatMap((step) => STATUSES.map((status) => [`${step}|${status}`, serverPhases(step, status)])),
    );
    expect(mirrored).toEqual(served);
  });

  test("a record that carries no phases states no phase, whatever its step and status", () => {
    // FE-8: the client used to infer the three states from `progress_step`
    // when `phases` was absent. Both APIs always send them, so that path only
    // ever guessed; a record without them now states nothing.
    const { steps } = c3Vocabulary();
    for (const step of steps) {
      for (const status of STATUSES) {
        const view = buildProgressionView({ status, progress_step: step });
        expect({ step, status, origin: view.origin, states: view.segments.map((segment) => segment.state), done: view.done }).toEqual({
          step,
          status,
          origin: "none",
          states: ["pending", "pending", "pending"],
          done: 0,
        });
      }
    }
    const source = readFileSync(path.join(WEB, "src/components/uz/progression-phases.ts"), "utf-8");
    expect(source).not.toMatch(/"progress_step",\s*\[/);
    expect(source).not.toContain('origin: "server_phases" | "progress_step"');
  });

  test("the count is stated only when the server's phases were read", () => {
    const screen = readFileSync(path.join(WEB, "src/components/uz/plan-generation-progress.tsx"), "utf-8");
    expect(screen).toContain('const countKnown = view.origin === "server_phases";');
    expect(screen).not.toContain("prog.countInferred");
    for (const tag of LOCALES) expect(localeBundle(tag)["prog.countInferred"], tag).toBeUndefined();
  });
});

test.describe("nothing is remembered on the client", () => {
  test("the same record always builds the same view", () => {
    // The previous build kept a high-water mark of the furthest stage it had
    // SEEN, which no reload could restore, so a refresh disagreed with the
    // server. Two independent builds of one record must be identical.
    const record = job({ status: "failed", progress_step: "verify_complete_artifact" });
    const first = buildProgressionView(record);
    const second = buildProgressionView(record);
    expect(first.segments).toEqual(second.segments);
    expect([first.done, first.active, first.fraction]).toEqual([
      second.done,
      second.active,
      second.fraction,
    ]);
  });

  test("the view reads only the fields the API actually returns", () => {
    const source = readFileSync(
      path.join(WEB, "src/components/uz/progression-phases.ts"),
      "utf-8",
    );
    // The record type is the contract: anything read must be on the wire.
    expect(source).toContain("status?: string | null;");
    expect(source).toContain("progress_step?: string | null;");
    expect(source).toContain("phases?: unknown;");
  });
});
