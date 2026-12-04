/**
 * WHAT A LISTED GENERATION REACHED, FROM ITS PERSISTED OUTCOME (S2, web half).
 *
 * A doctor draft is stored `succeeded` whether or not a plan was generated, so
 * the status alone cannot say what a list row is. The engine persists the
 * run's terminal outcome with the result (generation_outcome.py, 79d4fce,
 * contract 9426b30) and every list carries it:
 *
 *   completed_four_language  a verified plan, four languages ready
 *   draft_incomplete         a saved draft to complete
 *   stopped_technical        no verified plan: a technical stop
 *
 * Every web list that shows a job (patient chart, inbox review queue) reads it
 * through this one function, so a technical stop is never painted as a draft
 * plan awaiting approval (staging 61560468 and bbc6df55, 2026-10-11:
 * staging-probes/S2-web/before.txt).
 */
export type JobOutcome = "completed_four_language" | "draft_incomplete" | "stopped_technical";
const OUTCOMES: readonly string[] = ["completed_four_language", "draft_incomplete", "stopped_technical"];
const SETTLED = new Set(["succeeded", "approving", "approved", "rejected"]);

export function jobOutcome(value: unknown): JobOutcome | null {
  return typeof value === "string" && OUTCOMES.includes(value) ? (value as JobOutcome) : null;
}

/** The locale key that names a listed job: its outcome when that is not a completed plan, else its status. */
export function jobLifecycleKey(job: { status: string; outcome?: unknown }): string {
  const outcome = jobOutcome(job.outcome);
  if (SETTLED.has(job.status) && outcome === "stopped_technical") return "planOutcome_stopped_technical";
  if (job.status === "succeeded" && outcome === "draft_incomplete") return "planOutcome_draft_incomplete";
  return `planLifecycle_${job.status}`;
}

/** A job whose record holds a generated plan the doctor can review as one. */
export function jobHasPlan(job: { status: string; outcome?: unknown }): boolean {
  return SETTLED.has(job.status) && jobOutcome(job.outcome) !== "stopped_technical";
}
