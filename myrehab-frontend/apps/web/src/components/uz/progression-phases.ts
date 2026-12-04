/**
 * The three phases a doctor is shown, and the one table that places every step
 * the pipeline can report.
 *
 * THE CONTRACT
 *   1. Understanding patient and safety
 *   2. Retrieving evidence and constructing rehabilitation
 *   3. Verifying the complete plan
 *
 * Deterministic server work — access and consent guards, a routing decision,
 * persistence — happens BETWEEN these. It is not a phase, so it does not get a
 * segment, and it never advances or retreats the count. The record still says a
 * run is in it, and the screen says so in those words.
 *
 * WHY THE MAPPING IS DATA AND WHY IT IS HERE
 * One pipeline reports progress (C1/C3): its five step names map onto the
 * three phases here, and the server's own phases (C3, always present) are what
 * the screen draws.
 *
 * The step table places a raw `progress_step` only to say WHERE the run is
 * (inside a phase, between two, lifecycle, unknown) and how far inside the
 * running phase. The three phase states come from the server's `phases` and
 * nowhere else; a record without them states no phase.
 *
 * PROGRESS COMES FROM THE RECORD AND NOTHING ELSE. No timer advances anything
 * here, and no quantity is reported that the server did not state: the phase
 * count is the phases the record says were passed, and the position inside the
 * running phase is the index of the step the server named within the ordered
 * list of steps that phase holds. Both numbers are the server's.
 */
export type SegmentState = "done" | "running" | "stopped" | "skipped" | "pending";

export type DialSegment = {
  /** Stable identity for the React key and for the row test. */
  id: string;
  /** Corpus key, when one exists for this phase. */
  labelKey: string | null;
  /** What to render when the corpus has no entry — supplied by whoever named
      the phase, so a phase this client has never heard of is still legible. */
  labelDefault: string;
  state: SegmentState;
};

export type DialView = {
  /** Where the segments came from. `client` is the incumbent 18-step pipeline. */
  source: "server" | "client";
  segments: DialSegment[];
  /** Segments reported FINISHED. A running segment is never counted. */
  done: number;
  /** Index of the running segment, or -1 when the position is not known. */
  active: number;
  /** How far through the running segment, 0..1. */
  fraction: number;
  /** Work is still outstanding, so the canvas must keep re-arming its loop. */
  unfinished: boolean;
  failed: boolean;
};

/** One phase exactly as the server sends it (schemas.py JobStatusResponse.phases). */
export type ServerPhasePayload = {
  id?: unknown;
  index?: unknown;
  label_key?: unknown;
  label_default?: unknown;
  state?: unknown;
  physical_calls?: unknown;
};

/* The server's own words for a phase's state, mapped onto what the ring draws.
   An unrecognised word becomes `pending`, never `done`: the dial must not claim
   a phase finished because a future backend invented a state name for it.

   ONE COPY, EXPORTED. This vocabulary existed twice — here and in
   `progression-phases.ts` — and only the second one was ever rendered, because
   the doctor's screen folds the server's rows onto its three phases before the
   dial sees them. A backend adding a state word would have been mapped in
   whichever file the next author opened, and the dial is where a dial's
   vocabulary looks like it lives. It is defined here, beside `SegmentState`,
   and imported there. */
export const SERVER_STATE: Readonly<Record<string, SegmentState>> = {
  done: "done",
  complete: "done",
  completed: "done",
  succeeded: "done",
  running: "running",
  active: "running",
  in_progress: "running",
  stopped: "stopped",
  failed: "stopped",
  blocked: "stopped",
  held: "stopped",
  skipped: "skipped",
  pending: "pending",
  queued: "pending",
};

export type ProgressionPhaseId = "understanding" | "constructing" | "verifying";

export type PipelineId = "candidate";

export type ProgressionPhase = {
  id: ProgressionPhaseId;
  labelKey: string;
  labelDefault: string;
};

/** The three phases, in the order the owner's contract states them. */
export const PROGRESSION_PHASES: readonly ProgressionPhase[] = [
  {
    id: "understanding",
    labelKey: "prog.phase.understanding",
    labelDefault: "Understanding the patient and safety",
  },
  {
    id: "constructing",
    labelKey: "prog.phase.constructing",
    labelDefault: "Retrieving evidence and constructing the rehabilitation",
  },
  {
    id: "verifying",
    labelKey: "prog.phase.verifying",
    labelDefault: "Verifying the complete plan",
  },
];

const PHASE_INDEX: Readonly<Record<ProgressionPhaseId, number>> = {
  understanding: 0,
  constructing: 1,
  verifying: 2,
};

/**
 * ── the CANDIDATE three-layer pipeline ──
 * The five names `candidate_pipeline._run` passes to `report_progress`
 * (candidate_pipeline.py:710, 798, 824, 918), pinned by
 * tests/unit/test_three_layers_in_production.py::test_the_dial_follows_the_layers.
 * The same four ids are what `CandidateOutcome.phases()` publishes as
 * `JobStatusResponse.phases`, minus `retrieve_evidence`, which is retrieval
 * rather than a model layer.
 */
export const CANDIDATE_PHASE_OF_STEP: Readonly<
  Record<string, ProgressionPhaseId | null>
> = {
  /* Every clinical step the pipeline reports, IN THE SERVER'S RUN ORDER
     (domain/progress_steps.py PROGRESS_STEPS) and placed where the server's
     own table puts it (_STEP_PHASE). The order is the position inside a phase
     ("step 2 of 3"), so it is the server's order, not an alphabet. Unplaced,
     prepare_case, check_readiness, match_exercises, validate_prescriptions,
     bind_demonstrations and prepare_review read as "unknown" and the ring fell
     back to 0 mid-run. */
  prepare_case: "understanding",
  assess_patient_context: "understanding",
  check_readiness: "understanding",
  match_exercises: "constructing",
  retrieve_evidence: "constructing",
  author_grounded_rehabilitation_plan: "constructing",
  validate_prescriptions: "verifying",
  verify_complete_artifact: "verifying",
  // The one bounded repair, reported by layer 3 while it corrects what it
  // rejected: the verifying phase continuing, never a fourth phase (spec 4.6).
  repair_rejected_artifact_paths: "verifying",
  recheck_repaired_artifact_paths: "verifying",
  bind_demonstrations: "verifying",
  prepare_review: "verifying",
};

/**
 * Steps that are the job's lifecycle rather than either pipeline's work.
 *
 * `queued`, `waiting_for_capacity` and `building_use_case` mean nothing has
 * started. The three restart markers mean the run lost its worker and is being
 * picked up again (jobs/recovery.py:185 and :350, job_repo.py:931). `cancelled`
 * is written over the step by `job_repo.cancel`, which is why a cancelled run
 * can no longer say where it stopped. `done` is the finished marker.
 */
const LIFECYCLE: ReadonlySet<string> = new Set([
  "",
  // The experimental single_llm strategy's one request (owner 2026-10-16): the server gives
  // it no phase (domain/progress_steps._STEP_PHASE, test_only_a_c3_layer_step_has_a_phase), so
  // its dial reads from the job's status alone, as the server's phase states do.
  "author_complete_plan_single_request",
  "queued",
  "waiting_for_capacity",
  "waiting_for_ai_service",
  "building_use_case",
  "awaiting_restart",
  "requeued_after_interruption",
  "resuming_after_restart",
  "clinical_context_review",
  "presentations_incomplete",
  "cancelled",
  "done",
]);

/** Lifecycle steps that mean the run was interrupted and is being resumed. */
const INTERRUPTED: ReadonlySet<string> = new Set([
  "awaiting_restart",
  "requeued_after_interruption",
  "resuming_after_restart",
]);

/**
 * The v2 engine's wait for the AI service (jobs/ai_service_wait.py, owner
 * decision NEVER-FAIL-TRANSIENT). An attempt ended for a cause outside the case
 * (the provider unreachable, rate-limited, erroring or slow, the attempt clock
 * spent): the job goes back to `queued` with this step, keeps every completed
 * call, and is claimed again after a backoff of 15 s doubling to 300 s. It is
 * neither a failure nor a lost worker, and nothing runs it during the backoff,
 * so the record reads `liveness: "stuck"` (job_repo.liveness_of: no heartbeat)
 * while the run is in fact waiting as designed.
 */
const WAITING_FOR_SERVICE: ReadonlySet<string> = new Set(["waiting_for_ai_service"]);

/** Job states the server can no longer move out of. */
const SETTLED: ReadonlySet<string> = new Set([
  "succeeded",
  "failed",
  "cancelled",
  "approving",
  "approved",
  "rejected",
  "needs_clinician_input",
]);

const ORDER: Readonly<Record<PipelineId, readonly string[]>> = {
  candidate: Object.keys(CANDIDATE_PHASE_OF_STEP),
};

const TABLE: Readonly<Record<PipelineId, Readonly<Record<string, ProgressionPhaseId | null>>>> = {
  candidate: CANDIDATE_PHASE_OF_STEP,
};

/** Steps of one pipeline that belong to one phase, in the server's own order. */
function stepsInPhase(pipeline: PipelineId, phase: ProgressionPhaseId): string[] {
  return ORDER[pipeline].filter((step) => TABLE[pipeline][step] === phase);
}

export type StepPlacementKind = "phase" | "between" | "lifecycle" | "unknown";

export type StepPlacement = {
  kind: StepPlacementKind;
  /** The raw step, exactly as the record carries it. Never painted as copy. */
  step: string;
  pipeline: PipelineId | null;
  /** The phase this step IS, when it is one. */
  phase: ProgressionPhaseId | null;
  /** The last phase completed by the time this step runs. */
  reached: ProgressionPhaseId | null;
  /** This step's 1-based position among the steps its phase holds, and how
      many that phase holds. Both are the server's own ordered vocabulary. */
  within: number;
  of: number;
  /** A lifecycle step that says the run lost its worker and is coming back. */
  interrupted: boolean;
  /** A lifecycle step that says the run is waiting for the AI service and
      resumes by itself, keeping its completed work (v2 ai_service_wait). */
  waitingForService: boolean;
};

/**
 * What the reported step IS.
 *
 * Four answers, and they must stay four. Collapsing "this run has not started"
 * into "this build cannot place this step" is the defect that showed a healthy
 * generation as 0/10 "Securing the generation request" for minutes (job
 * 38b5000f, uzcure.com, 2026-09-01); collapsing an unknown step into a phase
 * would be worse, because it would assert progress nobody reported.
 */
export function placeStep(rawStep: string | null | undefined): StepPlacement {
  const step = (rawStep || "").trim();
  const base: StepPlacement = {
    kind: "unknown",
    step,
    pipeline: null,
    phase: null,
    reached: null,
    within: 0,
    of: 0,
    interrupted: false,
    waitingForService: false,
  };
  if (LIFECYCLE.has(step)) {
    return { ...base, kind: "lifecycle", interrupted: INTERRUPTED.has(step), waitingForService: WAITING_FOR_SERVICE.has(step) };
  }
  const pipeline: PipelineId | null = step in CANDIDATE_PHASE_OF_STEP ? "candidate" : null;
  if (pipeline === null) return base;

  const phase = TABLE[pipeline][step];
  if (phase) {
    const steps = stepsInPhase(pipeline, phase);
    return {
      ...base,
      kind: "phase",
      pipeline,
      phase,
      reached: PHASE_INDEX[phase] > 0 ? PROGRESSION_PHASES[PHASE_INDEX[phase] - 1].id : null,
      within: steps.indexOf(step) + 1,
      of: steps.length,
    };
  }

  // Deterministic server work. What the run has FINISHED is the last phase
  // EVERY step of which comes before this one — not merely the phase of the
  // nearest earlier step — so a step between two of one phase's steps can
  // never pull the count back. Whole phases only.
  const order = ORDER[pipeline];
  const at = order.indexOf(step);
  let reached: ProgressionPhaseId | null = null;
  for (const candidate of PROGRESSION_PHASES) {
    const steps = stepsInPhase(pipeline, candidate.id);
    if (!steps.length) continue;
    if (steps.every((earlier) => order.indexOf(earlier) < at)) reached = candidate.id;
    else break;
  }
  return { ...base, kind: "between", pipeline, reached };
}

/** One phase exactly as the server publishes it in `JobStatusResponse.phases`. */
export type ServerPhaseRow = {
  id?: unknown;
  index?: unknown;
  label_key?: unknown;
  label_default?: unknown;
  state?: unknown;
  physical_calls?: unknown;
};

/** A server phase whose id this build cannot place onto one of the three. */
export type UnplaceablePhase = {
  id: string;
  labelKey: string | null;
  labelDefault: string;
  state: SegmentState;
};

export type ProgressionView = DialView & {
  /** Where the three states came from: the server's own phases, or nowhere
      (a record carrying none states nothing). */
  origin: "server_phases" | "none";
  placement: StepPlacement;
  /** Phases the server ran that map onto none of the three. Never dropped and
      never folded into a phase — the screen names them separately. */
  unplaceable: UnplaceablePhase[];
  /** The server can no longer move this job out of its status. */
  settled: boolean;
};

/** The job fields this view is built from. Nothing else is read. */
export type ProgressionRecord = {
  status?: string | null;
  progress_step?: string | null;
  phases?: unknown;
};

function segments(states: readonly SegmentState[]): DialSegment[] {
  return PROGRESSION_PHASES.map((phase, index) => ({
    id: phase.id,
    labelKey: phase.labelKey,
    labelDefault: phase.labelDefault,
    state: states[index],
  }));
}

function assemble(
  states: SegmentState[],
  placement: StepPlacement,
  status: string,
  origin: ProgressionView["origin"],
  unplaceable: UnplaceablePhase[],
): ProgressionView {
  const settled = SETTLED.has(status);
  const failed = status === "failed" || status === "cancelled";
  const active = states.indexOf("running");
  const rows = segments(states);
  return {
    source: origin === "server_phases" ? "server" : "client",
    origin,
    segments: rows,
    done: states.filter((state) => state === "done").length,
    active,
    // Only a running phase has an inside, and the position in it is the index
    // of the step the server named among that phase's own steps.
    fraction: active >= 0 && placement.kind === "phase" && placement.of > 0
      ? placement.within / placement.of
      : 0,
    // The dial re-arms its animation on this, and the animation carries
    // LIVENESS. A settled run has none: `mark_needs_clinician_input` leaves
    // every phase pending, and reading "work outstanding" off that had the
    // head still orbiting on a job that had already ended.
    unfinished: !settled,
    failed: failed || states.some((state) => state === "stopped"),
    placement,
    unplaceable,
    settled,
  };
}

/**
 * The three phases, their states, and where the run actually is.
 *
 * Everything is recomputed from the record on every read, so a refresh, a
 * reconnect after a dropped poll and a resumed run all reconstruct the same
 * view from the same durable fields. Nothing is remembered on the client — the
 * previous build kept a high-water mark of the furthest phase it had SEEN,
 * which no reload could restore and which therefore disagreed with the server
 * after every refresh. It is not needed: `mark_failed` deliberately does not
 * overwrite `progress_step` (job_repo.py:628), so a failed run still names the
 * phase it stopped in, and a cancelled one honestly does not.
 */
export function buildProgressionView(job: ProgressionRecord | null | undefined): ProgressionView {
  const status = (job?.status || "queued").trim() || "queued";
  const placement = placeStep(job?.progress_step);
  const served = Array.isArray(job?.phases) ? (job?.phases as ServerPhaseRow[]) : null;

  /* THE SERVER'S PHASES FIRST. Under C3 every record carries the three phases
     (routes.py phases_for, from the durable step, status and ledger), so this
     is the only path that states a phase. A phase id this build cannot place is named on its own in
     `unplaceable`, never folded into one of the three. */
  if (served && served.length) {
    const folded: (SegmentState | null)[] = [null, null, null];
    const unplaceable: UnplaceablePhase[] = [];
    for (const row of served) {
      if (!row || typeof row !== "object") continue;
      const id = typeof row.id === "string" ? row.id.trim() : "";
      if (!id) continue;
      const state =
        typeof row.state === "string" ? (SERVER_STATE[row.state.trim()] ?? "pending") : "pending";
      const serverDefault = typeof row.label_default === "string" && row.label_default.trim() ? row.label_default.trim() : "";
      /* A phase the server names by neither key nor wording is a step, named in
         the reader's language; its id is never turned into English words. */
      const labelKey =
        typeof row.label_key === "string" && row.label_key.trim() ? row.label_key.trim() : serverDefault ? null : "planProgressStepUnnamed";
      const labelDefault = serverDefault || "Step";
      /* The server may name a phase by its own id (understanding /
         constructing / verifying — progress_steps.phases_reached) or by a
         step id from either pipeline. Board round 3 executed the checked-in
         parser against the new rows and got three unplaceable phases and
         0/3; the phase vocabulary is accepted first now. */
      const phase =
        id in PHASE_INDEX
          ? (id as ProgressionPhaseId)
          : id in CANDIDATE_PHASE_OF_STEP
              ? CANDIDATE_PHASE_OF_STEP[id]
              : undefined;
      if (phase === undefined) {
        unplaceable.push({ id, labelKey, labelDefault, state });
        continue;
      }
      if (phase === null) continue; // deterministic work the server chose to name
      const at = PHASE_INDEX[phase];
      const current = folded[at];
      // Worst wins: a stopped phase is never redrawn as done because a second
      // row for the same phase finished. Only `done` is done: C3's `skipped`
      // (the phases after a failed one) fell through to it and drew a phase
      // that never ran as completed.
      folded[at] =
        current === "stopped" || state === "stopped"
          ? "stopped"
          : current === "running" || state === "running"
            ? "running"
            : current === "pending" || state === "pending"
              ? "pending"
              : current === "skipped" || state === "skipped"
                ? "skipped"
                : "done";
    }
    if (folded.some((state) => state !== null)) {
      return assemble(
        folded.map((state) => state ?? "pending"),
        placement,
        status,
        "server_phases",
        unplaceable,
      );
    }
    // Every row was unplaceable. The three phases still have no evidence
    // behind them, so they stay pending, the count is not stated, and the
    // rows are named on their own.
    return assemble(["pending", "pending", "pending"], placement, status, "none", unplaceable);
  }

  /* NO PHASES ON THE RECORD: NOTHING IS STATED. Both APIs put the three phases
     on every job record (myrehab-backend routes.py phases_for; the v2 engine
     the same), so the only record without them is one not read yet. The
     three stand pending and the count is unknown; no phase is inferred from
     `progress_step` (FE-8: the step-only path guessed a phase state the
     server never sent). */
  return assemble(["pending", "pending", "pending"], placement, status, "none", []);
}

/** The phase the doctor is being told about, or null when the record names none. */
export function runningPhase(view: ProgressionView): ProgressionPhase | null {
  if (view.active >= 0) return PROGRESSION_PHASES[view.active] ?? null;
  const stopped = view.segments.findIndex((segment) => segment.state === "stopped");
  return stopped >= 0 ? PROGRESSION_PHASES[stopped] : null;
}
