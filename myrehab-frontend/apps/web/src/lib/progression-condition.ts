/**
 * THE PROGRESS SCREEN STATES ITS OWN CONDITION.
 *
 * The plan screen already does (lib/plan-condition.ts, `data-plan-condition`).
 * The progress screen did not: what it told the doctor was scattered over a
 * dozen hooks (`data-progression-state`, `data-ring`, `data-segments`, one
 * `data-state` per row, the refusal on the notice, the count in an sr-only
 * span) and over English sentences, and each rebuild of the screen broke the
 * specs that read them one hook at a time (Align UI rebuild 8c863cd1: 34
 * specs, state vocabulary, title copy, retired class names).
 *
 * This is ONE typed statement of what the screen is showing, built from the
 * same values the screen renders — the component resolves every sentence it
 * paints from these copy references, so the statement and the pixels cannot
 * disagree. It is written, as JSON, on the screen root
 * (`[data-screen="progress"][data-progression-condition]`); specs read it and
 * resolve each copy reference through the same tables the screen reads
 * (the locale files, planRunCopy, the clinical stage labels), never through
 * English literals.
 *
 * Nothing here decides anything. The component decides; this only states.
 */
import type { DialSegmentState } from "@/components/uz/generation-dial";
import type { ProgressionOutcomeId } from "@/components/uz/progression-outcome";
import { clinicalStageCaption, clinicalStageLabel, clinicalStageSkipped } from "@/components/uz/clinical-progress-stages";
import { planRunCopy, type PlanRunCopy } from "@/lib/plan-run-copy";

/**
 * A piece of copy the screen shows, named by the table it is read from:
 *   locale        src/locales/<lang>.json[key]
 *   run           planRunCopy[lang][key] (lib/plan-run-copy.ts)
 *   stage         clinicalStageLabel({ id: key }, t): locale `prog.stage.<key>`
 *   stageSkipped  clinicalStageSkipped(t): locale `prog.stage.skipped`
 *   stageCaption  clinicalStageCaption(t): locale `prog.stage.caption`
 *   text          the server's own label, verbatim (a phase this build has no key for)
 */
export type CopyTable = "locale" | "run" | "stage" | "stageSkipped" | "stageCaption" | "text";
export type CopyRef = { table: CopyTable; key: string };

/**
 * What the screen claims about the run, in one word.
 *   loading   no record has been read yet
 *   live      the record is being followed and the run is going
 *   unread    the last poll could not be read; the last record is shown
 *   waiting   the run waits for the AI service and resumes by itself (v2
 *             progress_step waiting_for_ai_service); its `stuck` liveness is
 *             the server's backoff, not a stall
 *   stalled   the record says nothing is executing the run (liveness stuck)
 *   refused   the server refused the read (401/403/404/410); nothing is claimed as live
 *   settled   the run has an outcome (see `outcome`)
 */
export type ProgressionState = "loading" | "live" | "unread" | "waiting" | "stalled" | "refused" | "settled";

/** A row's time, as the screen prints it. */
export type ProgressionRowTime =
  /** A duration measured from the record's own boundaries. */
  | { kind: "measured"; seconds: number; text: string }
  /** A clock counting from `since`, plus the closed intervals before it. */
  | { kind: "running"; since: string; baseSeconds: number }
  /** The row ran, and the record cannot establish for how long. */
  | { kind: "unrecorded" }
  /** Nothing to time (not started, not performed, conditional). */
  | { kind: "none" };

export type ProgressionRow = {
  /** A clinical stage id, or one of the three phase ids on a record without stages. */
  id: string;
  state: DialSegmentState;
  /** Part of the clinical-validation sector of the ring. */
  validation: boolean;
  label: CopyRef;
  stateLabel: CopyRef;
  time: ProgressionRowTime;
};

export type ProgressionCondition = {
  state: ProgressionState;
  outcome: null | {
    id: ProgressionOutcomeId;
    /** The clinic's own cancellation, named as such. */
    cancelled: boolean;
    /** The record's error code, verbatim (never painted). */
    code: string | null;
    name: CopyRef;
    body: CopyRef;
    /** The reason line, when one is painted (it is not when it repeats the body). */
    reason: CopyRef | null;
    /** Where the run stopped, as painted ("Stopped in: …"); null when the record does not say. */
    stoppedIn: CopyRef | null;
    /** The one action offered. */
    action: "open-plan" | "retry" | "back" | null;
  };
  refused: null | { status: number | "identity"; notice: CopyRef };
  /** The one notice in the substate slot (unreadable, stalled, cancelling, restoring…). */
  notice: null | { kind: string; text: CopyRef | null };
  /** The record says this is not the run's first attempt; the screen says it continued. */
  resumed: boolean;
  /** The run lost its worker and is being picked back up (a lifecycle marker). */
  restoring: boolean;
  /** Which record field the phase view came from, where the step is, and the raw step. */
  origin: "server_phases" | "none";
  placement: "phase" | "between" | "lifecycle" | "unknown";
  step: string;
  /** The rows the rail lists and the dial draws, in order. */
  rows: { of: "clinical_stages" | "phases"; list: ProgressionRow[] };
  /** The count the dial prints: done over counted. Null when the record cannot establish it. */
  count: null | { done: number; total: number };
  /** The legend: generation and clinical-validation tallies. */
  groups: { generation: [number, number]; validation: [number, number] | null };
  /** The panel heading. */
  title: CopyRef;
  /** The line at the centre of the dial: where the run is, or how it ended. */
  centre: CopyRef;
  /** What the running row is doing now (never a checklist; nothing here is claimed done). */
  work: CopyRef[];
  /** The elapsed clock: the record field it counts from (created_at includes the queue),
      and the seconds it shows once the run has stopped (null while it ticks). */
  elapsed: null | { from: "created_at" | "started_at"; seconds: number | null };
};

/**
 * The words a copy reference stands for, in `lang`. The screen paints through
 * this, and a reader resolves the statement through it with the locale bundle
 * as `locale`, so both read the same table.
 */
export function resolveCopy(ref: CopyRef, lang: string, locale: (key: string) => string): string {
  switch (ref.table) {
    case "locale":
      return locale(ref.key);
    case "run": {
      const table = (planRunCopy as Record<string, PlanRunCopy>)[lang] ?? planRunCopy.en;
      return String(table[ref.key as keyof PlanRunCopy] ?? "");
    }
    case "stage":
      return clinicalStageLabel({ id: ref.key }, (key, fallback) => locale(key) || fallback || "");
    case "stageSkipped":
      return clinicalStageSkipped((key, fallback) => locale(key) || fallback || "");
    case "stageCaption":
      return clinicalStageCaption((key, fallback) => locale(key) || fallback || "");
    case "text":
      return ref.key;
  }
}

/** The statement as the screen writes it. */
export function writeProgressionCondition(condition: ProgressionCondition): string {
  return JSON.stringify(condition);
}
