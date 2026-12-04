import type { CallRecord, Fixture, TimelineEntry } from "../fixtures";

/**
 * Engine progress step -> the owner's process label.
 *
 * Every key is a value of PROGRESS_STEPS (app/features/plan_generation/domain/progress_steps.py). A step
 * the engine reported but this table does not know is shown under its own engine name, never dropped.
 * One engine step carries a label that is not in the owner's list, because no owner label describes it
 * truthfully: `check_readiness` (the readiness gate and the clinical safety review of Call 1's answer).
 * The owner's "Preparing Monitoring/Safety" has no engine step of its own and is never
 * shown. `validate_prescriptions` binds the registry's own instructions in the plan language
 * (candidate_pipeline bind_media(include_media=False)) and validates the prescriptions, so it carries
 * "Resolving Instructions"; `bind_demonstrations` binds media after verification ("Matching Media").
 */
export const STEP_LABEL: Readonly<Record<string, string>> = {
  queued: "progress.step.queued",
  waiting_for_capacity: "progress.step.waitingForCapacity",
  waiting_for_ai_service: "progress.step.waitingForAiService",
  prepare_case: "progress.step.preparingContext",
  assess_patient_context: "progress.step.understandingPatient",
  check_readiness: "progress.step.checkingReadiness",
  match_exercises: "progress.step.matchingExercises",
  retrieve_evidence: "progress.step.resolvingEvidenceGaps",
  author_grounded_rehabilitation_plan: "progress.step.authoringRehabilitation",
  validate_prescriptions: "progress.step.resolvingInstructions",
  verify_complete_artifact: "progress.step.verifyingPlan",
  repair_rejected_artifact_paths: "progress.step.verifyingPlan",
  recheck_repaired_artifact_paths: "progress.step.verifyingPlan",
  bind_demonstrations: "progress.step.matchingMedia",
  prepare_review: "progress.step.preparingDoctorReview",
  awaiting_restart: "progress.step.awaitingRestart",
  resuming_after_restart: "progress.step.resumingAfterRestart",
  presentations_incomplete: "progress.step.presentationsIncomplete",
  done: "progress.step.done",
};

/** The engine's three logical calls, by stage. */
export const CALL_LABEL: Readonly<Record<string, string>> = {
  assess_patient_context: "progress.call.assess",
  author_grounded_rehabilitation_plan: "progress.call.author",
  verify_complete_artifact: "progress.call.verify",
  repair_rejected_artifact_paths: "progress.call.repair",
  recheck_repaired_artifact_paths: "progress.call.recheck",
};

export interface ProgressRow {
  key: string;
  labelKey: string | null;
  steps: string[];
  lifecycle: boolean;
  startMs: number;
  endMs: number;
  timings: string[];
}

export interface CallSpan {
  callNo: number;
  stage: string;
  startMs: number;
  endMs: number;
  record: CallRecord | undefined;
}

export interface Progression {
  rows: ProgressRow[];
  calls: CallSpan[];
  totalMs: number;
}

const SHOWN_LIFECYCLE = new Set(["queued", "prepare_review", "done"]);

/** Rows in the order the engine passed through them; consecutive steps with one label form one row. */
export function buildProgression(fixture: Fixture): Progression {
  const timeline: TimelineEntry[] = [...fixture.progression.timeline].sort((a, b) => a.seq - b.seq);
  const rows: ProgressRow[] = [];
  for (const entry of timeline) {
    if (entry.kind !== "step" && entry.kind !== "lifecycle") continue;
    const step = entry.step ?? "";
    if (entry.kind === "lifecycle" && !SHOWN_LIFECYCLE.has(step)) continue;
    const labelKey = STEP_LABEL[step] ?? null;
    const last = rows[rows.length - 1];
    if (last && labelKey !== null && last.labelKey === labelKey) {
      last.steps.push(step);
      last.timings.push(entry.timing);
      continue;
    }
    rows.push({
      key: `${entry.seq}-${step}`,
      labelKey,
      steps: [step],
      lifecycle: entry.kind === "lifecycle" && step !== "prepare_review",
      startMs: entry.at_ms,
      endMs: entry.at_ms,
      timings: [entry.timing],
    });
  }
  const totalMs = fixture.progression.total_ms;
  rows.forEach((row, index) => {
    row.endMs = index + 1 < rows.length ? rows[index + 1].startMs : totalMs;
  });
  const records = new Map(fixture.accounting.calls.map((call) => [call.call_no, call]));
  const calls: CallSpan[] = [];
  for (const entry of timeline) {
    if (entry.kind === "call_start" && entry.call_no !== undefined) {
      calls.push({ callNo: entry.call_no, stage: entry.stage ?? "", startMs: entry.at_ms, endMs: totalMs, record: records.get(entry.call_no) });
    } else if (entry.kind === "call_end" && entry.call_no !== undefined) {
      const span = calls.find((c) => c.callNo === entry.call_no);
      if (span) span.endMs = entry.at_ms;
    }
  }
  return { rows, calls, totalMs };
}

export type PhaseState = "pending" | "active" | "done";

export function rowState(row: ProgressRow, elapsedMs: number, totalMs: number): PhaseState {
  if (elapsedMs >= totalMs) return "done";
  if (elapsedMs < row.startMs) return "pending";
  if (elapsedMs >= row.endMs && row.endMs > row.startMs) return "done";
  if (row.endMs === row.startMs && elapsedMs > row.startMs) return "done";
  return "active";
}

export function callState(call: CallSpan, elapsedMs: number): PhaseState {
  if (elapsedMs < call.startMs) return "pending";
  if (elapsedMs < call.endMs) return "active";
  return "done";
}

export const REPLAY_SPEEDS = [1, 2, 5, 10, 20] as const;

/** Format a recorded duration as m:ss.s — a measurement, never an estimate. */
export function formatMs(ms: number): string {
  const safe = Math.max(0, ms);
  const minutes = Math.floor(safe / 60000);
  const seconds = (safe % 60000) / 1000;
  return `${minutes}:${seconds.toFixed(1).padStart(4, "0")}`;
}
