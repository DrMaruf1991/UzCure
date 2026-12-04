"use client";

/**
 * Live generation: durable clinical stages, three clinical phase groups, and outcome.
 * New event-capable jobs drive the dial from clinical_stages. Historical records
 * retain their explicitly labelled phase dial; missing stage history is not invented.
 *
 * WHAT THE DOCTOR IS TOLD
 *   1. Understanding patient and safety
 *   2. Retrieving evidence and constructing rehabilitation
 *   3. Verifying the complete plan
 * and, when it settles, exactly one of four states: PLAN READY FOR REVIEW,
 * CLINICAL REVIEW REQUIRED, GENERATION HELD, TECHNICAL FAILURE.
 *
 * Deterministic server work — the access and consent guards, a routing
 * decision, persistence — happens between the phases and is named as that. It
 * is not a phase and never moves the historical phase count. An event-capable
 * job can report a deterministic clinical stage with its own durable state.
 *
 * EVERYTHING IS THE RECORD. GET /plans/jobs/{id} carries `progress_step`,
 * `status`, `liveness`, `attempt_count`, `failure_class`, `error_code`, and on
 * a job that produced one, `phases` and `result`. This screen renders those and
 * holds no memory of its own, so a refresh, a dropped poll and a resumed run
 * all rebuild the same view from the same durable fields. The previous build
 * kept a client-side high-water mark of the furthest stage it had seen, which
 * no reload could restore; it is gone, and `progress_step` — which
 * `mark_failed` deliberately preserves — is what says where a stopped run got
 * to.
 *
 * NO INVENTED QUANTITY. The count is completed reported clinical stages, or
 * completed reported phases for a historical record. There is no percentage, no ETA, and no timer that
 * advances anything: the elapsed clock counts, and nothing else moves without
 * a new answer from the server. The running head on the dial carries liveness
 * and never progress.
 *
 * WHY IT DOES NOT HAND OVER BY ITSELF. The screen this sits inside swaps to
 * the plan the moment a job settles (doctor-plan-review-gate.tsx:479), so a
 * terminal state rendered here used to exist for a single frame — which is not
 * a state anybody can read. The four terminal states are the contract of this
 * view, so the run's outcome is stated here and the doctor moves on when they
 * choose. Nothing is skipped and no outcome is announced twice.
 *
 * That makes the handover this view's responsibility on BOTH branches. The
 * overlay has its Continue button; the backgrounded badge is the other one, and
 * it was missing — a run that settled while minimized left the gate on the
 * progress branch with no way forward but a reload, because `onSettled` is the
 * only thing that advances it now. The badge names the state and opens the card
 * that holds the button. progression-handover-gate.spec.ts drives both paths
 * through the real review gate.
 *
 * A REFUSAL IS NOT AN UNREADABLE POLL. 401, 403, 404 and 410 are the server
 * answering; the loop stops and the screen says what was said, instead of
 * printing "the generation is still running on the server" over a job the
 * server has just refused or removed.
 *
 * The stage vocabulary is not owned here. `progression-phases.ts` holds the
 * table that places every step the three-layer pipeline reports onto the three
 * phases.
 */
import { isPlanVerdict, type PlanVerdict } from "@/lib/plan-verdicts";
import { GenerationDeadline } from "@/components/uz/generation-deadline";
import { type ReactNode, type Ref, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

import { apiFetch } from "@/lib/api";
import { hasCompleteGeneration } from "@/lib/generation-completion";
import { readRefusal, refusalText } from "@/lib/refusal";
import { useJobPoll } from "@/lib/use-job-poll";
import { anchorServerNow, monotonicNow, type ClockAnchor } from "@/lib/poll-clock";
import { fill, useLanguage } from "@/lib/i18n";
import { PlanDocumentLocale } from "./plan-document-locale";
import { bcp47OfPlanLanguage } from "@/lib/plan-language";
import { type InstrumentState } from "@/components/uz/progression-instrument";
import { Alert } from "@/components/uz/ui/alert";
import { Button } from "@/components/uz/primitives";
import { ConfirmDialog } from "@/components/uz/confirm-dialog";
import { Divider, FancyButton, RiIcon, StatusBadge, Tag } from "@/components/uz/align";
import { ComposerShell } from "@/components/uz/composer-shell";
import { GenerationDial, type DialSegmentState, type GenerationDialSegment } from "@/components/uz/generation-dial";
import { formatDateTime } from "@/lib/i18n/datetime";
import { planRunCopy } from "@/lib/plan-run-copy";
import { cn } from "@/lib/utils";
import { clinicalPhaseStates, clinicalPhaseTimings, clinicalStageCaption, clinicalStageLabel, clinicalStageNamed, clinicalStageTiming, readClinicalStages } from "./clinical-progress-stages";
import { readDraftGlance } from "./draft-glance";
import {
  resolveCopy,
  writeProgressionCondition,
  type CopyRef,
  type ProgressionCondition,
  type ProgressionRowTime,
} from "@/lib/progression-condition";
import { type DialSegment } from "./progression-phases";
import type { JobRecord, StageTiming } from "@/lib/job-contract";
import {
  PROGRESSION_PHASES,
  buildProgressionView,
  runningPhase,
  type ProgressionView,
} from "./progression-phases";
import { CANDIDATE_PHASE_OF_STEP } from "./progression-phases";
import {
  escalationReasonCopy,
  heldEvidence,
  resolveOutcome,
  type ProgressionOutcome,
} from "./progression-outcome";
import { counted } from "@/lib/i18n/counted";

/* The clinical-validation sector of the ring: the verifying group and the
   conditional repair pair it may run (clinical-progress-stages PHASE_GROUPS). */
const VALIDATION_STAGES: ReadonlySet<string> = new Set([
  "verify_complete_artifact",
  "repair_rejected_artifact_paths",
  "recheck_repaired_artifact_paths",
  "bind_demonstrations",
  "prepare_review",
]);
const REPAIR_STAGES: ReadonlySet<string> = new Set(["repair_rejected_artifact_paths", "recheck_repaired_artifact_paths"]);

/* Every locale sentence this screen paints is named by a copy reference
   (lib/progression-condition.ts), so the condition it states and the words it
   paints are one value. The fallback travels with its key, once. */
const FALLBACKS = new Map<string, string>();
function L(key: string, fallback: string): CopyRef {
  FALLBACKS.set(key, fallback);
  return { table: "locale", key };
}

/** Terminal job states: polling stops and the run has an outcome. */
const TERMINAL = new Set([
  "succeeded",
  "failed",
  "cancelled",
  "approving",
  "approved",
  "rejected",
  "needs_clinician_input",
]);

/** Terminal states in which a plan EXISTS. A ready plan opens by itself: the
    three-screen contract (docs/mandates/2026-09-05-three-screen-doctor-ux-mandate.md)
    says PLAN READY → the Generated Plan, with nothing to click in between. */
const PRODUCED_PLAN = new Set(["succeeded", "approving", "approved", "rejected"]);

/** Still cancellable server-side (DELETE /plans/jobs/{id} refuses anything else). */
const CANCELLABLE = new Set(["queued", "running"]);

/* useLayoutEffect in the browser; the static export renders this component on
   the server too, where a layout effect has nothing to measure. */
const useIsomorphicLayoutEffect = typeof window === "undefined" ? useEffect : useLayoutEffect;

/**
 * What the server's refusal means, in the doctor's language.
 *
 * The 401 arm is a fallback and is measured as such: `apiFetch` broadcasts a
 * session-ending event on every 401 its one session refresh cannot recover
 * (lib/api.ts) and the session provider flips
 * the whole workspace to signed-out, so this overlay unmounts before it can
 * render anything. That is the right answer for an expired session, and it is
 * why the reviewed scenario — a doctor whose session expires mid-run left in
 * front of a modal saying the generation continues — does not occur for 401.
 * It occurs for 403, 404 and 410, which broadcast nothing. The arm stays
 * because a caller reaching this component outside that broadcast must still
 * not be told the run is continuing.
 */
function refusalCopy(status: number | "identity"): { key: string; fallback: string } {
  if (status === "identity") {
    return { key: "prog.refused.forbidden", fallback: "You do not have access to this plan preparation." };
  }
  if (status === 401) {
    return {
      key: "prog.refused.signedOut",
      fallback:
        "Sign in again to view the current status.",
    };
  }
  if (status === 403) {
    return {
      key: "prog.refused.forbidden",
      fallback:
        "You do not have access to this plan preparation.",
    };
  }
  return {
    key: "prog.refused.gone",
    fallback:
      "This plan preparation is no longer available.",
  };
}

/** The record this screen renders; the shape is the program's C3 (lib/job-contract). */
export type GenerationJob = JobRecord;
export type { StageTiming };

/** `2:42` from whole seconds; the same shape as the elapsed clock. */
function secondsLabel(seconds: number): string {
  const whole = Math.max(0, Math.round(seconds));
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
}

/** The only clock on this screen. It re-renders itself, never the stage, and
    counts from the server's own time (C3 server_time), not this machine's. */
function ElapsedClock({ from, to, anchor, baseSeconds = 0 }: {
  from: string | null | undefined;
  to: string | null | undefined;
  anchor: ClockAnchor | null;
  baseSeconds?: number;
}) {
  /* Re-rendered each second; the server's time comes from the anchor and the
     monotonic clock it was taken on (OBS-01), the wall clock only without one. */
  const [clock, setClock] = useState(() => ({ monotonic: monotonicNow(), wall: Date.now() }));
  useEffect(() => {
    if (to) return;
    const timer = setInterval(() => setClock({ monotonic: monotonicNow(), wall: Date.now() }), 1000);
    return () => clearInterval(timer);
  }, [to]);
  const start = from ? Date.parse(from) : NaN;
  if (!Number.isFinite(start)) return <>0:00</>;
  const end = to ? Date.parse(to) : anchorServerNow(anchor, clock.monotonic) ?? clock.wall;
  return <>{secondsLabel(baseSeconds + Math.max(0, (end - start) / 1000))}</>;
}


export function PlanGenerationProgress({
  jobId,
  onSettled,
  onLeave,
  onBackground,
  minimized = false,
  onRestore,
  patient,
  documentLangCode = null,
  initialJob = null,
  documentsNotAttached = 0,
}: {
  jobId: string;
  /** How many attachments the server left out of this generation (POST
      /plans/jobs `documents_not_attached`); the plan names them again. */
  documentsNotAttached?: number;
  /** The record the gate already read, so the screen does not read it twice at mount. */
  initialJob?: GenerationJob | null;
  /** The assigned patient, carried into the stage so a hold is never read
      without knowing whose case it is (board review 2026-09-05). */
  patient?: { id: number | null; name?: string | null; diagnosis?: string | null };
  /** BCP 47 tag of the plan's language, for an incumbent record's held detail. */
  documentLangCode?: string | null;
  /** Hand the run to the screen that owns the plan. Called BY THE POLL that
      observes a produced plan — a ready plan opens by itself — and by the
      fallback button for a doctor who returns to a backgrounded run. */
  onSettled?: (job: GenerationJob) => void;
  /** The way out of a run that produced NO plan: a hold, a failure or a
      cancellation is explained here and the doctor goes back to the case
      input to revise and generate again. There is no fourth screen. */
  onLeave?: () => void;
  /** Hand the run to the background badge and let the doctor keep working. */
  onBackground?: () => void;
  /** Backgrounded: render only the badge. Polling is unchanged, because the
      generation did not stop when the doctor looked away. */
  minimized?: boolean;
  onRestore?: () => void;
}) {
  const { t, lang } = useLanguage();
  const say = (ref: CopyRef) => resolveCopy(ref, lang, (key) => t(key, FALLBACKS.get(key) ?? ""));
  const [cancelling, setCancelling] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [retryNote, setRetryNote] = useState("");
  const dialogRef = useRef<HTMLDivElement | null>(null);
  /* Read at hand-over time, so a new callback identity never restarts the
     poll loop and never re-fires the hand-over. */
  const onSettledRef = useRef(onSettled);
  useEffect(() => {
    onSettledRef.current = onSettled;
  }, [onSettled]);
  const until = useCallback((record: GenerationJob) => TERMINAL.has(record.status), []);
  const { job, read, anchor, refresh } = useJobPoll(jobId, { initial: initialJob, patientId: patient?.id ?? null, until });

  /* Hand over as soon as the server delivers a plan. A failed run stays here
     and is explained. Guard effect replays from delivering the same job twice.
     BEFORE PAINT: from a passive effect the "plan ready" frame could be painted
     for one frame before the plan replaced it, and that frame moves the page
     (patient line 44->22 px, the terminal area pushing the footer 68 px: CLS
     0.0365, reproduced 1 in 8 on a slowed browser). A layout effect hands over
     before the browser paints, so that frame never reaches the screen. */
  const handedOverJob = useRef<string | null>(null);
  /* THE REASON IS WHERE THE DOCTOR LANDS. A run that stopped without a plan
     is explained below the instrument; on a short window (1366x768 at 150 %:
     347 px of workflow) that explanation began off-screen. Once per outcome,
     if its first lines are not fully in view, the outcome's start is brought
     into view in the one scroller. A window where it already fits moves
     nothing. */
  const outcomeRef = useRef<HTMLElement | null>(null);
  const revealedOutcome = useRef<string | null>(null);
  useIsomorphicLayoutEffect(() => {
    if (!job || !PRODUCED_PLAN.has(job.status) || handedOverJob.current === jobId) return;
    handedOverJob.current = jobId;
    onSettledRef.current?.(job);
  }, [job, jobId]);

  // Focus enters the stage when it opens; Escape sends the run to the
  // background. Tab is not trapped: this is a screen with a way out below it.
  useEffect(() => {
    if (minimized) return;
    /* Without scrolling: focusing a stage taller than the window scrolled the
       workflow panel by a timing-dependent amount, so the screen could open
       with the patient line and the top of the instrument out of sight
       (1366x657: headline at 291, 347 or 401 px for the same layout). */
    dialogRef.current?.focus({ preventScroll: true });
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onBackground?.();
        return;
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onBackground, minimized]);

  const [cancelNote, setCancelNote] = useState<CopyRef | null>(null);
  /* ONE CLICK DID NOT STOP A GENERATION (FE-8): Cancel asks first, in the
     same confirmation every consequential action uses (ConfirmDialog), and
     only the confirmation sends DELETE. */
  const [confirmingCancel, setConfirmingCancel] = useState(false);
  const cancel = useCallback(async () => {
    setCancelling(true);
    setCancelNote(null);
    try {
      const response = await apiFetch(`/plans/jobs/${encodeURIComponent(jobId)}`, { method: "DELETE" });
      // The server's answer decides what is said: a refusal (the run already
      // settled, or is not cancellable) is not a cancellation.
      if (response.status >= 500) {
        setCancelNote(L("prog.cancelUnreachable", "Cancellation could not be confirmed. Checking the current status."));
      } else if (!response.ok) {
        setCancelNote(L("prog.cancelRefused", "Cancellation was not confirmed. The latest available status is shown."));
      } else {
        setCancelNote(L("prog.cancelRequested", "Checking whether cancellation is complete."));
      }
      refresh();
    } catch {
      setCancelNote(L("prog.cancelUnreachable", "Cancellation could not be confirmed. Checking the current status."));
      refresh();
    } finally {
      setCancelling(false);
    }
  }, [jobId, refresh]);

  /* C5: a technical failure the server marked retryable continues the SAME
     job: only the failed layer is re-dispatched and the completed ones are
     replayed. CONTRACT_CHANGED is the exception: the checkpoint is discarded
     and every layer runs again, still on this job id, and the screen says so. */
  const retry = useCallback(async () => {
    setRetrying(true);
    setRetryNote("");
    try {
      const response = await apiFetch(`/plans/jobs/${encodeURIComponent(jobId)}/retry`, { method: "POST" }, 30000);
      // The route refuses by code (limit, superseded, not retryable, another run, policy): say which (M8).
      if (!response.ok) setRetryNote(refusalText(t, await readRefusal(response)));
    } catch {
      setRetryNote(t("prog.retry.refused", "Preparation did not restart. The current status is shown."));
    } finally {
      setRetrying(false);
      refresh();
    }
  }, [jobId, refresh, t]);

  const status = job?.status ?? "queued";
  const stuck = job?.liveness === "stuck";
  const resumed = (job?.attempt_count ?? 0) > 1;
  const running = !TERMINAL.has(status);
  /* Still following the run. A refusal ends that: the record on screen is the
     last one the server let us read, and nothing here may go on presenting it
     as live — not the stall warning, which is a claim about a heartbeat nobody
     can see, not the polite announcement, and not Cancel, which would send a
     request to the endpoint that has just refused this one. */
  const watching = running && read.kind !== "refused";
  const canCancel = CANCELLABLE.has(status) && watching;

  /* One description of the run, built from the record and read by the dial,
     the rows, the badge and the announcement — so there is a single answer to
     "which phase is this in" instead of each of them deciding separately. */
  const view: ProgressionView = buildProgressionView(job);
  const outcome = resolveOutcome(job);
  const outcomeBody = outcome ? t(outcome.body.key, outcome.body.fallback) : '';
  const outcomeReason = outcome?.reason ? t(outcome.reason.key, outcome.reason.fallback) : null;
  const phase = runningPhase(view);
  const { placement } = view;
  /* WAITING FOR THE AI SERVICE (v2 jobs/ai_service_wait.py). The attempt ended
     for a cause outside the case; the job is `queued` again, keeps every
     completed call and is claimed again after a server backoff. Nothing runs
     it during that backoff, so the record says `liveness: "stuck"` — which is
     the design, not a stall, and the screen must not say "nothing is
     executing" over a run the server will resume by itself. The API publishes
     no next-attempt time on the job read, so none is shown, and no
     percentage or ETA is invented. */
  const configurationHold = status === "queued" && job?.configuration_hold === "clinical_policy_approval_required" && read.kind !== "refused";
  const waitingForService = running && read.kind !== "refused" && placement.waitingForService;
  /* THE WAIT STATES ITS CAUSE (job contract `wait`). An operator hold is not
     "the AI service is slow": waiting never ends it, and the one submission
     deadline keeps running (staging job 05d9d0e9 was held for source
     permission while this screen said the AI service was busy). */
  /* THE ENGINE'S TYPED HOLD CLASS DECIDES THE WORDS (jobs/ai_service_wait
     hold_class). Only `transient` is the AI service; `internal`
     (UNEXPECTED_ERROR, SETTINGS_UNAVAILABLE) is this service's own fault and
     was painted "Waiting for the AI service" (Fable LOW-1, 2026-10-09). */
  const holdClass = waitingForService ? job?.wait?.hold_class ?? null : null;
  const operatorHold = holdClass === "operator_hold";
  const internalHold = holdClass === "internal";
  const typedHold = operatorHold || internalHold;
  const sourcePermissionHold = operatorHold && job?.wait?.code === "SOURCE_PERMISSION_REQUIRED";
  const holdTitleRef: CopyRef = sourcePermissionHold
    ? L("prog.hold.source.title", "On hold: an evidence source is not authorized")
    : internalHold
    ? L("prog.hold.internal.title", "Paused by a fault in this service")
    : L("prog.hold.operator.title", "On hold for an administrator");
  const holdBodyRef: CopyRef = sourcePermissionHold
    ? L("prog.hold.source.body", "An evidence source this plan requires is not yet authorized for use in this service. Waiting does not resolve this; an administrator has been alerted. If it is not resolved within the plan's time limit, you will receive a draft that states this cause.")
    : internalHold
    ? L("prog.hold.internal.body", "Generation is paused by a fault inside this service, not by the AI service. Completed work is retained. The recorded job state will show whether generation can continue.")
    : L("prog.hold.operator.body", "Generation is on hold for a cause only an administrator can resolve; an administrator has been alerted. Waiting does not resolve it. If it is not resolved within the plan's time limit, you will receive a draft that states this cause.");

  /* THE LINE THAT SAYS WHERE THE RUN IS.
     Four cases, and they must stay four. A step this build cannot place is NOT
     a run that has not started — rendering both as "preparing" is how a
     healthy generation showed as not begun for minutes (job 38b5000f,
     2026-09-01). It is also not a phase: naming one would assert progress the
     server never reported. The raw step is carried in a data attribute for
     diagnosis and never painted, because an internal stage name is not
     something a clinician can act on. */
  const stateLineRef: CopyRef = configurationHold
    ? L("prog.configurationPolicy.title", "Waiting for an approved clinical policy")
    : typedHold
    ? holdTitleRef
    : waitingForService
    ? L("prog.line.waiting", "Waiting for the AI service")
    : phase
    ? L(phase.labelKey, phase.labelDefault)
    : placement.kind === "between"
      ? L("prog.line.between", "Preparing the next phase")
      : placement.kind === "unknown"
        ? L("prog.line.unplaceable", "Running a phase this screen cannot name")
        : placement.interrupted
          ? L("prog.line.resuming", "Picking the run back up")
          : L("prog.line.preparing", "Preparing to begin");
  const stateLine = say(stateLineRef);

  const phaseLabelRef = (segment: DialSegment): CopyRef =>
    segment.labelKey ? L(segment.labelKey, segment.labelDefault) : { table: "text", key: segment.labelDefault };

  /* A settled run that produced a plan did not stop anywhere, so it is never
     asked where it did. `approving`, `approved` and `rejected` are included
     because each of them IS a delivered plan the doctor has already reached. */
  const producedPlan = ["succeeded", "approving", "approved", "rejected"].includes(status);
  /* The phase a stopped run stopped in, when the record still names one.
     Deterministic server work is a real answer here too: a run that died
     while persisting stopped somewhere the record can name, and reporting
     "no phase" would throw that away. */
  /* A C3 hold stops at the END of a phase: the record's phases say
     understanding is done and nothing is active, and progress_step names the
     step it was in. That phase is where it stopped (final review M5); a phase
     the record still calls pending (a cancelled run) is never claimed. */
  const placedDone = view.segments.find((segment) => segment.id === placement.phase && segment.state === "done");
  const stoppedWhereRef: CopyRef | null = phase
    ? L(phase.labelKey, phase.labelDefault)
    : placement.kind === "between"
      ? L("prog.line.between", "Preparing the next phase")
      : placedDone
        ? phaseLabelRef(placedDone)
        : null;

  const outcomeKey = outcome && !producedPlan ? `${jobId}:${outcome.id}` : null;
  useEffect(() => {
    const element = outcomeRef.current;
    if (!outcomeKey || !element || revealedOutcome.current === outcomeKey) return;
    revealedOutcome.current = outcomeKey;
    const body = element.querySelector<HTMLElement>("[data-outcome-body]") ?? element;
    const frame = element.closest<HTMLElement>(".rehab-workflow")?.getBoundingClientRect();
    const bottom = frame ? Math.min(frame.bottom, window.innerHeight) : window.innerHeight;
    const top = frame ? Math.max(frame.top, 0) : 0;
    const box = body.getBoundingClientRect();
    if (box.top >= top && box.bottom <= bottom) return;
    element.scrollIntoView({ block: "start" });
  }, [outcomeKey]);

  const handOver = () => {
    if (job) onSettled?.(job);
  };

  /* THE REFUSAL, FOR EVERY BRANCH THAT MAKES A CLAIM ABOUT THE RUN.
     `read.kind === "refused"` was consumed by the overlay alone, so the badge
     went on saying "Generating plan…" with a pulsing dot and
     data-progression-state="live" after a 403/404/410 — measured against the
     running stack on 2026-09-04, held for eight seconds on 403 and indefinitely
     on 404, with the poll loop already stopped. A doctor working elsewhere is
     left believing a generation is in flight, so they do not re-run it and do
     not escalate; and because `onSettled` fires from the Continue button alone,
     nothing can ever recover the badge. A refusal is as terminal for what this
     screen may claim as an outcome is. */
  const refused = read.kind === "refused" ? read.status : null;

  /* The phase count is stated only when the record carries the server's
     phases. Nothing is inferred from `progress_step` (FE-8): a record without
     phases (not read yet) is "not reported", never 0/3. */
  const countKnown = view.origin === "server_phases";
  /* Phase wall time comes from durable clinical boundaries, including retrieval. */
  /* THE PHASE STATES, computed once: the instrument, the timeline and the
     headline all project the same three values from the record. */
  const clinicalStages = readClinicalStages(job?.clinical_stages);
  const glance = readDraftGlance(job?.draft_glance, lang);
  const timings = clinicalPhaseTimings(clinicalStages, job?.completed_at ?? null, running);
  const clinicalGroups = clinicalPhaseStates(clinicalStages);
  const currentClinicalStage = clinicalStages?.find((stage) => stage.state === "active");
  // Older persisted clinical ledgers omitted optional repair boundaries. The
  // durable current step still names actual work; show it without inventing
  // missing interval rows or a completed-stage count.
  const currentCorrectionStep = running && ["repair_rejected_artifact_paths", "recheck_repaired_artifact_paths"].includes(String(job?.progress_step)) ? String(job?.progress_step) : null;
  const replayingRecordedWork = Boolean(running && resumed && clinicalStages && !currentClinicalStage && clinicalStages.some(stage => stage.state === "failed"));
  const phaseStates: InstrumentState[] = view.segments.map((segment) => {
    const raw = clinicalGroups?.[segment.id] ?? (segment.state === "running" ? "active" : segment.state === "skipped" ? "pending" : segment.state);
    const settled = (!running || read.kind === "refused") && raw === "active" ? "stopped" : raw;
    return (["done", "active", "stopped", "failed"].includes(settled) ? settled : "pending") as InstrumentState;
  });
  const recordedStoppedSegment = clinicalGroups ? view.segments[phaseStates.indexOf("stopped")] : null;
  const recordedStoppedRef = stoppedWhereRef ?? (recordedStoppedSegment ? phaseLabelRef(recordedStoppedSegment) : null);
  const recordedStoppedWhere = recordedStoppedRef ? say(recordedStoppedRef) : null;
  const activePhase = view.segments[phaseStates.indexOf("active")]?.id ?? null;
  const resolving = activePhase === "verifying" && /repair/.test(String(job?.progress_step || ""));
  const PHASE_HEADLINE: Record<string, { key: string; fallback: string }> = {
    understanding: { key: "prog.headline.understanding", fallback: "Understanding the patient" },
    constructing: { key: "prog.headline.constructing", fallback: "Building individualized rehabilitation" },
    verifying: { key: "prog.headline.verifying", fallback: "Verifying the rehabilitation plan" },
  };
  const headline = outcome
    ? t(outcome.name.key, outcome.name.fallback)
    : refused !== null
      ? t("prog.badge.refused", "This generation can no longer be read")
      : resolving
        ? t("prog.headline.resolving", "Resolving verification findings")
        : activePhase && PHASE_HEADLINE[activePhase]
          ? t(PHASE_HEADLINE[activePhase].key, PHASE_HEADLINE[activePhase].fallback)
          : t("composer.gen.title", "Generating plan");
  /* Before the first read there are no segments yet; the three phases stand
     in, unlit, so the form is on screen from the first paint. */
  const instrumentSegments: DialSegment[] = view.segments.length
    ? view.segments
    : PROGRESSION_PHASES.map((phase) => ({ id: phase.id, labelKey: phase.labelKey, labelDefault: phase.labelDefault, state: "pending" as const }));
  // New jobs may report durable clinical events; legacy jobs retain their
  // explicitly labelled phase view. Never fill missing event history from phases.

  const displayHeadline = !outcome && refused === null && configurationHold
    ? t("prog.configurationPolicy.title", "Waiting for an approved clinical policy")
    : !outcome && refused === null && typedHold
    ? say(holdTitleRef)
    : !outcome && refused === null && waitingForService
    ? t("prog.waiting.title", "Waiting for the AI service")
    : !outcome && refused === null && currentCorrectionStep
    ? clinicalStageLabel({ id: currentCorrectionStep }, t)
    : !outcome && refused === null && currentClinicalStage
    ? clinicalStageLabel(currentClinicalStage, t)
    : replayingRecordedWork ? t("prog.recovery.resumingRecorded", "Resuming recorded work") : headline;

  /* THE MILESTONES ARE THE DURABLE LEDGER, AND NOTHING ELSE.
     `stage_timeline` is written to `plan_generation_calls` as each call starts
     and closes, so it survives a reload, a reconnect and a worker restart. This
     used to accumulate steps in a ref mutated during render instead, which had
     two costs. A discarded render could leave a facet the record never
     reported; and, worse, a reader who reloaded — or whose run lost its worker
     and was picked up again — got an EMPTY set, because the accumulator starts
     empty and `progress_step` names only one step. Measured on the deployed
     screen before this change: the restoring state drew ZERO milestone facets
     while the ledger held three completed calls. The brief's rule is that
     reconnect reconstructs the exact current visual state and that recovery
     never resets the instrument; a ledger read does both by construction. */
  const step = String(job?.progress_step || "");

  /* WHAT IS HAPPENING NOW, AND WHY IT IS NOT A CHECKLIST.
     These are not milestones and they never tick: they are what the running
     stage DOES, taken from what that layer receives and produces in
     candidate_pipeline.py. They are shown under the running stage only, so
     nothing here claims anything completed. */
  const LAYER_WORK: Readonly<Record<string, ReadonlyArray<{ key: string; fallback: string }>>> = {
    assess_patient_context: [
      { key: "prog.work.readCase", fallback: "Reading the clinical record" },
      { key: "prog.work.facts", fallback: "Establishing what the case states" },
      { key: "prog.work.quality", fallback: "Assessing how complete the record is" },
      { key: "prog.work.readiness", fallback: "Judging whether rehabilitation is appropriate now" },
    ],
    retrieve_evidence: [
      { key: "prog.work.retrieve", fallback: "Retrieving the supporting evidence" },
      { key: "prog.work.appraise", fallback: "Keeping what answers the case" },
    ],
    author_grounded_rehabilitation_plan: [
      { key: "prog.work.select", fallback: "Selecting appropriate exercises" },
      { key: "prog.work.individualise", fallback: "Individualising the prescription" },
      { key: "prog.work.progression", fallback: "Building progression and regression" },
      { key: "prog.work.monitoring", fallback: "Preparing what to monitor" },
    ],
    author_complete_plan_single_request: [
      { key: "prog.work.singleRequest", fallback: "Reading the record and constructing the plan in one request" },
      { key: "prog.work.select", fallback: "Selecting appropriate exercises" },
      { key: "prog.work.individualise", fallback: "Individualising the prescription" },
    ],
    verify_complete_artifact: [
      { key: "prog.work.claims", fallback: "Checking every claim against its evidence" },
      { key: "prog.work.doses", fallback: "Checking doses against the catalogue" },
      { key: "prog.work.precautions", fallback: "Checking precautions and contraindications" },
      { key: "prog.work.consistency", fallback: "Checking the plan is consistent with itself" },
    ],
    repair_rejected_artifact_paths: [
      { key: "prog.work.repair", fallback: "Correcting what verification rejected" },
    ],
    recheck_repaired_artifact_paths: [
      { key: "prog.work.recheck", fallback: "Checking corrected details" },
    ],
  };
  /* The running stage is the ledger's own open row when there is one, and the
     step the server names otherwise. Never a guess from elapsed time. */
  const runningStage =
    currentClinicalStage?.id
    || (job?.stage_timeline || []).find((row) => row.state === "running")?.stage
    || (CANDIDATE_PHASE_OF_STEP[step] !== undefined ? step : "");
  const layerWork = clinicalStages && !currentClinicalStage ? [] : LAYER_WORK[runningStage] ?? [];
  /* The three markers `jobs/recovery.py` writes when a run lost its worker and
     is being picked up again. A lifecycle state, not a failure: the ring keeps
     every arc it has resolved rather than resetting. */
  const restoring = ["awaiting_restart", "requeued_after_interruption", "resuming_after_restart"].includes(step);
  const run = planRunCopy[lang];

  /* THE RING'S SEGMENTS: one per clinical stage the server reports, in its
     order; a historical record without stages keeps its three phases. The
     verifying group (and the conditional repair pair) is the
     clinical-validation sector the bracket marks. */
  const stageStateRef = (state: DialSegmentState): CopyRef =>
    state === "done"
      ? L("prog.state.done", "completed")
      : state === "current"
        ? L("prog.state.active", "in progress")
        : state === "failed" || state === "blocked"
          ? running && (resumed || waitingForService) ? L("prog.recovery.previousStop", "previously stopped here") : L("prog.state.stopped", "stopped here")
          : state === "skipped"
            ? { table: "stageSkipped", key: "" }
            : state === "optional"
              ? { table: "run", key: "stepRepairIfNeeded" }
              : L("prog.state.pending", "not started");
  /* A ROW'S TIME IS STATED, NEVER LEFT BLANK. A measured duration from the
     record's own boundaries (a stopped row ends at the run's terminal time —
     an accepted cancellation — never at a provider's clock); a clock for the
     row running now; and, for a row that ran but whose duration the record
     cannot establish, "not recorded". The Align rebuild (8c863cd1) printed
     nothing for all three, so a stopped stage's time was lost and an
     unrecordable duration read the same as a stage that never ran. */
  const rowTime = (state: DialSegmentState, timing: { state: string; seconds: number | null; runningSince: string | null } | undefined): ProgressionRowTime => {
    if (state === "todo" || state === "optional" || state === "skipped") return { kind: "none" };
    if (timing?.state === "running" && timing.runningSince && state === "current") return { kind: "running", since: timing.runningSince, baseSeconds: timing.seconds ?? 0 };
    if ((timing?.state === "complete" || timing?.state === "failed") && timing.seconds !== null) return { kind: "measured", seconds: timing.seconds, text: secondsLabel(timing.seconds) };
    return { kind: "unrecorded" };
  };
  type RunRow = GenerationDialSegment & { validation: boolean; seconds: number | null; startedAt: string | null; completedAt: string | null; labelRef: CopyRef; stateRef: CopyRef; clock: ProgressionRowTime };
  const terminalAt = job?.completed_at ?? null;
  const rows: RunRow[] = clinicalStages
    ? clinicalStages.map((stage) => {
        const repair = REPAIR_STAGES.has(stage.id);
        const state: DialSegmentState = stage.state === "done"
          ? "done"
          : stage.state === "active"
            ? running && refused === null ? "current" : "blocked"
            : stage.state === "stopped"
              ? "blocked"
            : stage.state === "failed"
              ? running && (resumed || waitingForService) ? "blocked" : "failed"
              : stage.state === "skipped"
                ? stage.started_at ? "blocked" : repair ? "optional" : "skipped"
                : repair ? "optional" : "todo";
        /* Only the row shown as running now may be a live clock: a previous
           attempt's open row is not running. */
        const clock = rowTime(state, clinicalStageTiming(stage, terminalAt, state === "current"));
        const labelRef: CopyRef = clinicalStageNamed(stage.id) ? { table: "stage", key: stage.id } : { table: "text", key: clinicalStageLabel(stage, t) };
        const stateRef = stageStateRef(state);
        return {
          id: stage.id,
          label: say(labelRef),
          state,
          stateLabel: say(stateRef),
          time: clock.kind === "measured" ? clock.text : null,
          validation: VALIDATION_STAGES.has(stage.id),
          seconds: clock.kind === "measured" ? clock.seconds : null,
          startedAt: stage.started_at,
          completedAt: stage.completed_at,
          labelRef,
          stateRef,
          clock,
        };
      })
    : instrumentSegments.map((segment, index) => {
        const raw = phaseStates[index] ?? "pending";
        const state: DialSegmentState = raw === "done" ? "done" : raw === "active" ? "current" : raw === "stopped" ? "blocked" : raw === "failed" ? "failed" : "todo";
        const clock = rowTime(state, timings.find((row) => row.phase === segment.id));
        const labelRef = phaseLabelRef(segment);
        const stateRef = stageStateRef(state);
        return {
          id: segment.id,
          label: say(labelRef),
          state,
          stateLabel: say(stateRef),
          time: clock.kind === "measured" ? clock.text : null,
          validation: segment.id === "verifying",
          seconds: clock.kind === "measured" ? clock.seconds : null,
          startedAt: null,
          completedAt: null,
          labelRef,
          stateRef,
          clock,
        };
      });
  /* What the count counts: every stage that is part of this run. The
     conditional repair pair joins it only once the server reports it ran. */
  const countedRows = rows.filter((row) => row.state !== "optional" && row.state !== "skipped");
  const doneCount = countedRows.filter((row) => row.state === "done").length;
  const generationRows = countedRows.filter((row) => !row.validation);
  const validationRows = countedRows.filter((row) => row.validation);
  const tally = (list: RunRow[]) => `${list.filter((row) => row.state === "done").length}/${list.length}`;
  const countKnownHere = Boolean(clinicalStages) || countKnown;
  const live = Boolean(job) && running && watching && refused === null && read.kind !== "unreadable" && !stuck && !configurationHold;
  const currentRow = rows.find((row) => row.state === "current") ?? null;

  /* THE ONE-LINE TICKER: the newest durable event the record carries (a stage
     starting or ending, by its own timestamp) — never a client log. The
     event's WORD is the row's typed state, the same word the stage list
     prints: a row that ended in `failed` or `stopped` ended by stopping, not
     by completing (staging jobs 270c0634 and f9416806, 2026-10-17: the
     verify stage's `completed_at` was announced as "completed" with a
     success icon while the record said `failed`). */
  const lastEvent = (() => {
    let latest: { at: number; iso: string; text: string; tone: "ok" | "info" | "stop" } | null = null;
    for (const row of rows) {
      for (const [iso, ended] of [[row.startedAt, false], [row.completedAt, true]] as const) {
        const at = iso ? Date.parse(iso) : NaN;
        if (!iso || !Number.isFinite(at) || (latest && latest.at >= at)) continue;
        const stopped = row.state === "failed" || row.state === "blocked";
        latest = {
          at,
          iso,
          text: `${row.label} — ${stopped ? row.stateLabel : ended ? t("prog.state.done", "completed") : t("prog.state.active", "in progress")}`,
          tone: stopped ? "stop" : ended ? "ok" : "info",
        };
      }
    }
    return latest;
  })();
  const clock = (iso: string | null | undefined) => formatDateTime(lang, iso ?? null, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  /* The request (durable admission) and the attempt now running, from the typed timing contract first. */
  const requestedAt = job?.timing?.admitted_at || job?.created_at || null;
  const attemptStartedAt = job?.timing?.current_attempt_started_at || job?.started_at || null;
  const laterAttempt = (job?.attempt_count ?? 1) > 1;

  /* The run's state as one badge, the same vocabulary as the review screen. */
  const badge = (tone: "success" | "neutral" | "warning" | "brand", key: string) => {
    const ref: CopyRef = { table: "run", key };
    return { tone, ref, text: say(ref) };
  };
  const statusBadge = outcome
    ? outcome.id === "plan_incomplete"
      ? { tone: "warning" as const, ref: L(outcome.name.key, outcome.name.fallback), text: t(outcome.name.key, outcome.name.fallback) }
      : outcome.id === "plan_ready"
      ? badge("success", "badgeReady")
      : outcome.id === "technical_failure"
        ? badge("neutral", outcome.cancelled ? "badgeCancelled" : "badgeFailed")
        : badge("warning", "badgeHeld")
    : refused !== null
      ? badge("neutral", "badgeUnavailable")
      : badge("brand", "badgeRunning");

  const validationState = validationRows.some((row) => row.state === "failed" || row.state === "blocked")
    ? { tone: "warning" as const, text: t("prog.state.stopped", "stopped here") }
    : validationRows.length && validationRows.every((row) => row.state === "done")
      ? { tone: "success" as const, text: run.valDone }
      : validationRows.some((row) => row.state !== "todo")
        ? { tone: "brand" as const, text: run.valRunning }
        : { tone: "neutral" as const, text: t("prog.state.pending", "not started") };
  const VERDICT: Record<PlanVerdict, { tone: "success" | "warning" | "danger"; text: string }> = {
    proceed: { tone: "success", text: run.verdictProceed },
    caution: { tone: "warning", text: run.verdictCaution },
    contraindicated: { tone: "danger", text: run.verdictContraindicated },
    insufficient_information: { tone: "danger", text: run.verdictInsufficient },
    evidence_unavailable: { tone: "danger", text: run.verdictEvidence },
    technical_interruption: { tone: "warning", text: run.verdictTechnical },
  };
  const verdict = isPlanVerdict(job?.verdict) ? VERDICT[job.verdict] : null;

  /* Real stage durations, proportional, once any stage has one. */
  const timed = rows.filter((row) => row.seconds !== null && row.seconds > 0);
  const timedTotal = timed.reduce((sum, row) => sum + (row.seconds ?? 0), 0);
  const longest = [...timed].sort((a, b) => (b.seconds ?? 0) - (a.seconds ?? 0)).slice(0, 3);

  const patientLine = patient
    ? [patient.name, patient.id !== null && patient.id !== undefined ? `ID ${patient.id}` : ""].filter(Boolean).join(" · ")
    : "";

  /* THE SUBSTATE SLOT: one message at a time, in this order of precedence.
     Every message is read from the record (or from the last read of it);
     none is a clock or a guess. */
  const refusalRef = read.kind === "refused" ? L(refusalCopy(read.status).key, refusalCopy(read.status).fallback) : null;
  const substate: { kind: string; text: CopyRef | null; node: ReactNode } | null = !job
    ? null
    : read.kind === "refused" && refusalRef
      ? {
          kind: "refused",
          text: refusalRef,
          node: (
            <Alert data-progression-refused={String(read.status)} role="alert" size="small" status="warning" variant="lighter">
              {say(refusalRef)}
            </Alert>
          ),
        }
      : configurationHold && watching
        ? { kind: "configuration_hold", text: L("prog.configurationPolicy.body", "Generation is waiting for an approved clinical policy. Your saved request remains queued; contact your administrator."), node: <Alert data-progression-waiting="clinical_policy_approval_required" role="status" size="small" status="information" variant="lighter">{t("prog.configurationPolicy.body", "Generation is waiting for an approved clinical policy. Your saved request remains queued; contact your administrator.")}</Alert> }
      : typedHold && watching
        ? {
            kind: internalHold ? "internal_hold" : "operator_hold",
            text: holdBodyRef,
            node: (
              <Alert data-progression-hold-class={holdClass ?? undefined} data-progression-waiting={job?.wait?.code ?? holdClass ?? "operator_hold"} role="status" size="small" status="warning" variant="lighter">
                <strong>{say(holdTitleRef)}</strong>{" "}
                {say(holdBodyRef)}
              </Alert>
            ),
          }
      : waitingForService && watching
        ? {
            kind: "waiting",
            text: L("prog.waiting.body", "The AI service did not answer this attempt. Generation resumes automatically, and the work already completed is kept."),
            node: (
              <Alert data-progression-waiting="ai_service" role="status" size="small" status="information" variant="lighter">
                <strong>{t("prog.waiting.title", "Waiting for the AI service")}</strong>{" "}
                {t("prog.waiting.body", "The AI service did not answer this attempt. Generation resumes automatically, and the work already completed is kept.")}
              </Alert>
            ),
          }
      : stuck && watching
        ? {
            kind: "stalled",
            text: L("prog.stalled", "Nothing is executing this generation right now."),
            node: (
              <Alert role="alert" size="small" status="warning" variant="lighter">
                {t("prog.stalled", "Nothing is executing this generation right now.")}
              </Alert>
            ),
          }
        : read.kind === "unreadable"
          ? {
              kind: "unreadable",
              text: L("prog.unreadable", "The current status is temporarily unavailable. The last known status is shown while we check again."),
              node: (
                <Alert data-progression-unread="true" role="status" size="small" status="information" variant="lighter">
                  {t("prog.unreadable", "The current status is temporarily unavailable. The last known status is shown while we check again.")}
                </Alert>
              ),
            }
          : cancelNote && running
            ? { kind: "cancelling", text: cancelNote, node: <Alert role="status" size="small" status="information" variant="lighter">{say(cancelNote)}</Alert> }
            : restoring && running
              ? {
                  kind: "restoring",
                  text: L("prog.resumed", "Preparation resumed after an interruption. Completed steps are shown below."),
                  node: <Alert role="status" size="small" status="warning" variant="lighter">{t("prog.resumed", "Preparation resumed after an interruption. Completed steps are shown below.")}</Alert>,
                }
              : running
                ? { kind: phase ? "phase" : "line", text: null, node: null }
                : null;

  /* The count the dial prints, the badge repeats and the nonvisual line
     reads: one value. The nonvisual line used to count every stage the
     record listed (the conditional repair pair included) while the dial
     counted the stages of this run, so the two disagreed on any record that
     listed the repair pair unrun. */
  const dialCount = countKnownHere ? `${doneCount}/${countedRows.length}` : "—";

  const titleRef: CopyRef = outcome
    ? L(outcome.name.key, outcome.name.fallback)
    : refused !== null
      ? L("prog.badge.refused", "This generation can no longer be read")
      : { table: "run", key: "runTitle" };
  const centreRef: CopyRef = running && refused === null
    ? currentCorrectionStep ? { table: "stage", key: currentCorrectionStep } : currentRow?.labelRef ?? (replayingRecordedWork ? L("prog.recovery.resumingRecorded", "Resuming recorded work") : stateLineRef)
    : statusBadge.ref;
  const workRefs: CopyRef[] = currentRow && refused === null ? layerWork.map((item) => L(item.key, item.fallback)) : [];
  const outcomeBodyRef = outcome ? L(outcome.body.key, outcome.body.fallback) : null;
  const outcomeReasonRef = outcome?.reason && outcomeReason && outcomeReason.trim() !== outcomeBody.trim() ? L(outcome.reason.key, outcome.reason.fallback) : null;
  const outcomeAction: "open-plan" | "retry" | "back" | null = !outcome
    ? null
    : producedPlan
      ? onSettled ? "open-plan" : null
      : outcome.id === "technical_failure" && job?.retryable === true
        ? "retry"
        : onLeave || onSettled ? "back" : null;
  const elapsedFrom = job?.created_at ? "created_at" as const : job?.started_at ? "started_at" as const : null;
  const elapsedStart = job ? Date.parse(job.created_at || job.started_at || "") : NaN;
  const elapsedEnd = job?.completed_at ? Date.parse(job.completed_at) : NaN;

  /* THE SCREEN'S OWN STATEMENT (lib/progression-condition.ts), from the values
     painted above and below. */
  const condition: ProgressionCondition = {
    state: !job
      ? "loading"
      : outcome
        ? "settled"
        : refused !== null
          ? "refused"
          : (configurationHold || waitingForService) && watching
            ? "waiting"
          : stuck && watching
            ? "stalled"
            : read.kind === "unreadable"
              ? "unread"
              : "live",
    outcome: outcome
      ? {
          id: outcome.id,
          cancelled: Boolean(outcome.cancelled),
          code: outcome.code,
          name: L(outcome.name.key, outcome.name.fallback),
          body: outcomeBodyRef!,
          reason: outcomeReasonRef,
          stoppedIn: producedPlan ? null : recordedStoppedRef,
          action: outcomeAction,
        }
      : null,
    refused: refused !== null && refusalRef ? { status: refused, notice: refusalRef } : null,
    notice: substate && substate.text ? { kind: substate.kind, text: substate.text } : null,
    resumed,
    restoring,
    origin: view.origin,
    placement: placement.kind,
    step: placement.step,
    rows: {
      of: clinicalStages ? "clinical_stages" : "phases",
      list: rows.map((row) => ({ id: row.id, state: row.state, validation: row.validation, label: row.labelRef, stateLabel: row.stateRef, time: row.clock })),
    },
    count: countKnownHere ? { done: doneCount, total: countedRows.length } : null,
    groups: {
      generation: [generationRows.filter((row) => row.state === "done").length, generationRows.length],
      validation: validationRows.length ? [validationRows.filter((row) => row.state === "done").length, validationRows.length] : null,
    },
    title: titleRef,
    centre: centreRef,
    work: workRefs,
    elapsed: elapsedFrom
      ? { from: elapsedFrom, seconds: Number.isFinite(elapsedStart) && Number.isFinite(elapsedEnd) ? Math.max(0, Math.round((elapsedEnd - elapsedStart) / 1000)) : null }
      : null,
  };
  const conditionStatement = writeProgressionCondition(condition);

  if (minimized) {
    return (
      <button
        className="rg-badge-run plan-gen-badge"
        data-run-badge=""
        data-progression-refused={refused === null ? undefined : String(refused)}
        data-progression-condition={conditionStatement}
        data-progression-state={outcome ? outcome.id : refused !== null ? "refused" : (configurationHold || waitingForService) ? "waiting" : "live"}
        onClick={onRestore}
        type="button"
      >
        {outcome || refused !== null || configurationHold ? null : <span aria-hidden="true" className="plan-gen-badge-dot" data-run-badge-live="" />}
        <span>
          {outcome
            ? t(outcome.name.key, outcome.name.fallback)
            : refused !== null
              ? t("prog.badge.refused", "This generation can no longer be read")
              : configurationHold
                ? t("prog.configurationPolicy.title", "Waiting for an approved clinical policy")
              : internalHold
                ? t("prog.badge.internalHold", "Paused by a fault in this service")
              : operatorHold
                ? t("prog.badge.hold", "On hold for an administrator")
              : waitingForService
                ? t("prog.badge.waiting", "Waiting for the AI service; resumes automatically")
                : t("composer.gen.bgBadge", "Generating plan…")}
        </span>
        {outcome ? (
          <span className="underline">{t("prog.badge.open", "Open the result")}</span>
        ) : refused !== null ? (
          <span className="underline">{t("prog.badge.refusedOpen", "View the available status")}</span>
        ) : null}
        {countKnownHere ? <span className="tabular">{dialCount}</span> : null}
        {outcome ? (
          <span aria-live="polite" className="sr-only" role="status">
            {t(outcome.name.key, outcome.name.fallback)}
          </span>
        ) : refused !== null ? (
          <span aria-live="polite" className="sr-only" role="status">
            {t("prog.badge.refused", "This generation can no longer be read")}
          </span>
        ) : null}
      </button>
    );
  }

  const outcomeTone = outcome?.id === "plan_ready" ? "ready" : outcome?.id === "technical_failure" ? "neutral" : "hold";
  const title = say(titleRef);
  const centreLabel = say(centreRef);

  const rowIcon = (state: DialSegmentState) =>
    state === "done"
      ? { name: "checkbox-circle-fill", tone: "text-success" }
      : state === "current"
        ? { name: "loader-4-line", tone: "text-primary animate-spin [animation-duration:1.6s] motion-reduce:animate-none" }
        : state === "failed"
          ? { name: "close-circle-fill", tone: "text-danger" }
          : state === "blocked"
            ? { name: "error-warning-fill", tone: "text-warning" }
            : state === "optional" || state === "skipped"
              ? { name: "indeterminate-circle-line", tone: "text-soft-foreground" }
              : { name: "checkbox-blank-circle-line", tone: "text-soft-foreground" };
  const badgeStatus = statusBadge.tone === "success" ? "success" : statusBadge.tone === "warning" ? "warning" : statusBadge.tone === "brand" ? "information" : "neutral";
  const badgeIcon = statusBadge.tone === "success" ? "checkbox-circle-fill" : statusBadge.tone === "warning" ? "error-warning-fill" : statusBadge.tone === "brand" ? "loader-4-line" : "close-circle-fill";

  return (
    <ComposerShell
      aria-labelledby="gen-progress-title"
      className="outline-none"
      current="progress"
      data-progression-origin={view.origin}
      data-progression-placement={placement.kind}
      data-progression-condition={conditionStatement}
      data-progression-state={outcome ? outcome.id : refused !== null ? "refused" : (configurationHold || waitingForService) ? "waiting" : "live"}
      data-progression-step={placement.step}
      data-screen="progress"
      ref={dialogRef}
      role="region"
      tabIndex={-1}
      rail={
        <>
          {/* THE STAGES, in the order the server runs them, grouped as the
              ring groups them; the running stage says what it is doing. */}
          {job && rows.length ? (
            <section aria-labelledby="gen-stages-title" className="grid gap-3 px-2" data-progression-phases="">
              <div className="flex items-baseline justify-between gap-2">
                <h3 className="text-label-sm text-foreground" id="gen-stages-title">{clinicalStages ? run.stagesTitle : t("prog.dial.caption", "phases completed")}</h3>
                {countKnownHere ? <span className="text-paragraph-xs text-soft-foreground tabular-nums">{doneCount}/{countedRows.length}</span> : null}
              </div>
              {[
                { key: "generation", title: run.dialGeneration, list: rows.filter((row) => !row.validation), counted: generationRows },
                { key: "validation", title: run.dialValidation, list: rows.filter((row) => row.validation), counted: validationRows },
              ]
                .filter((group) => group.list.length)
                .map((group) => (
                  <div className="grid gap-1" key={group.key}>
                    <p className="m-0 flex items-baseline justify-between text-paragraph-xs text-soft-foreground">
                      <span>{group.title}</span>
                      <span className="tabular-nums">{tally(group.counted)}</span>
                    </p>
                    <ol className="m-0 grid list-none gap-0.5 p-0" data-clinical-stage-list={clinicalStages ? "" : undefined}>
                      {group.list.map((row) => {
                        const now = row.state === "current";
                        const icon = rowIcon(row.state);
                        return (
                          <li
                            className={cn(
                              "grid grid-cols-[auto_minmax(0,1fr)] items-start gap-x-2.5 rounded-[10px] px-2 py-1.5",
                              now && "bg-surface-1 shadow-regular-xs ring-1 ring-line ring-inset",
                            )}
                            data-clinical-stage={clinicalStages ? row.id : undefined}
                            data-progression-phase={clinicalStages ? undefined : row.id}
                            data-state={row.state}
                            key={row.id}
                          >
                            <RiIcon className={cn("mt-px text-lg", icon.tone)} name={icon.name} />
                            <span className="grid min-w-0 gap-0.5">
                              <span data-phase-name="" className={cn("text-paragraph-sm", row.state === "todo" || row.state === "optional" || row.state === "skipped" ? "text-muted-foreground" : "text-foreground", now && "text-label-sm")}>
                                {row.label}
                              </span>
                              <span className={cn("text-paragraph-xs text-soft-foreground", row.state === "done" && "sr-only")}>{row.stateLabel}</span>
                              {now && layerWork.length && refused === null ? (
                                <ul aria-label={t("prog.work.aria", "What is happening now")} data-layer-work="" className="m-0 mt-1 grid list-none gap-0.5 p-0 text-paragraph-xs text-muted-foreground">
                                  {layerWork.map((item) => (
                                    <li className="flex items-start gap-1.5" key={item.key}>
                                      <span aria-hidden="true" className="mt-1.5 size-1 shrink-0 rounded-full bg-primary/60" />
                                      {t(item.key, item.fallback)}
                                    </li>
                                  ))}
                                </ul>
                              ) : null}
                              {/* The time under the name, not in a column beside it: a column
                                  sized to "не зафиксировано" squeezed the phase names until
                                  Russian and Uzbek words overflowed the rail. */}
                              <span className="text-paragraph-xs text-soft-foreground tabular-nums empty:hidden" data-phase-time="">
                                {row.clock.kind === "running"
                                  ? <ElapsedClock anchor={anchor} baseSeconds={row.clock.baseSeconds} from={row.clock.since} to={job?.completed_at} />
                                  : row.clock.kind === "measured"
                                    ? row.clock.text
                                    : row.clock.kind === "unrecorded"
                                      ? t("prog.times.unrecorded", "not recorded")
                                      : ""}
                              </span>
                            </span>
                          </li>
                        );
                      })}
                    </ol>
                  </div>
                ))}
              {view.unplaceable.length ? (
                <p className="m-0 text-paragraph-xs text-muted-foreground" data-progression-unplaceable="true">
                  {fill(t("prog.alsoRan", "Other recorded steps: {names}"), {
                    names: view.unplaceable.map((row) => (row.labelKey ? t(row.labelKey, row.labelDefault) : row.labelDefault)).join(", "),
                  })}
                </p>
              ) : null}
            </section>
          ) : null}

          {/* CLINICAL VALIDATION IS ITS OWN SURFACE: generated never implies validated. */}
          {job && validationRows.length ? (
            <>
              <Divider />
              <section aria-labelledby="gen-validation-title" className="grid gap-2.5 px-2">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-label-sm text-foreground" id="gen-validation-title">{run.dialValidation}</h3>
                  <StatusBadge status={validationState.tone === "success" ? "success" : validationState.tone === "warning" ? "warning" : validationState.tone === "brand" ? "information" : "neutral"}>
                    {validationState.text}
                  </StatusBadge>
                </div>
                {verdict ? (
                  <StatusBadge className="justify-self-start" icon={verdict.tone === "success" ? "checkbox-circle-fill" : verdict.tone === "warning" ? "error-warning-fill" : "alarm-warning-fill"} status={verdict.tone}>
                    {verdict.text}
                  </StatusBadge>
                ) : null}
                <p className="m-0 text-paragraph-xs text-muted-foreground">
                  {validationRows.every((row) => row.state === "todo") ? run.valPending : `${tally(validationRows)} · ${validationRows.map((row) => row.label).join(", ")}`}
                </p>
                <p className="m-0 flex items-start gap-2 rounded-[10px] bg-warning-soft px-2.5 py-2 text-paragraph-xs text-warning-soft-foreground">
                  <RiIcon className="mt-px text-sm" name="error-warning-line" />
                  <span>{run.valNote}</span>
                </p>
              </section>
            </>
          ) : null}

          {(running || producedPlan) && !(job && validationRows.length) ? (
            <p className="m-0 mt-auto flex items-start gap-2 px-2 text-paragraph-xs text-soft-foreground">
              <RiIcon className="mt-px text-base" name="shield-check-line" />
              <span>{t("prog.whileYouWait", "A generated plan is a draft. Nothing reaches the patient until you approve it.")}</span>
            </p>
          ) : null}
        </>
      }
    >
      {/* THE PANEL'S HEAD: the run, whose it is, and the two controls. */}
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3 px-5 pt-5 pb-4 sm:px-6">
        <div className="grid min-w-0 gap-1">
          <div className="flex flex-wrap items-center gap-2">
            <StatusBadge icon={badgeIcon} status={badgeStatus}>{statusBadge.text}</StatusBadge>
            {read.kind === "unreadable" || stuck ? null : live ? (
              <span className="inline-flex items-center gap-1.5 text-paragraph-xs text-soft-foreground">
                <span aria-hidden="true" className="size-1.5 animate-pulse rounded-full bg-success-solid motion-reduce:animate-none" />
                {run.live}
              </span>
            ) : null}
          </div>
          <h2 className="text-title-h6 text-foreground" id="gen-progress-title">{title}</h2>
          {/* Proper names remain outside browser translation. */}
          {patientLine ? (
            <p className="m-0 flex flex-wrap items-center gap-x-2 gap-y-1 justify-self-start text-paragraph-sm text-muted-foreground" data-progression-patient="" translate="no">
              <RiIcon className="text-base text-soft-foreground" name="user-heart-line" />
              <span className="font-medium text-foreground">{patient?.name || patientLine}</span>
              {patient?.name && patient.id !== null && patient.id !== undefined ? <span className="tabular-nums">ID {patient.id}</span> : null}
            </p>
          ) : null}
        </div>
        {/* THE CONTROLS KEEP THEIR PLACE: once a run stops they no longer
            apply, and they stay laid out, hidden from sight, from assistive
            technology and from the keyboard, so nothing under them moves. */}
        <div className="flex flex-wrap items-center gap-2">
          {onBackground ? (
            <Button
              aria-hidden={running ? undefined : true}
              className={cn(!running && "invisible")}
              data-reserved={running ? undefined : ""}
              disabled={!running}
              onClick={onBackground}
              size="sm"
              tabIndex={running ? undefined : -1}
              variant="secondary"
            >
              <RiIcon className="text-base" name="picture-in-picture-exit-line" />
              {t("composer.gen.action.background", "Run in background")}
            </Button>
          ) : null}
          <Button
            aria-hidden={canCancel ? undefined : true}
            className={cn(!canCancel && "invisible")}
            data-reserved={canCancel ? undefined : ""}
            data-cancel-generation=""
            disabled={cancelling || !canCancel}
            onClick={() => setConfirmingCancel(true)}
            size="sm"
            tabIndex={canCancel ? undefined : -1}
            variant="danger-outline"
          >
            <RiIcon className="text-base" name="close-line" />
            {t("composer.gen.action.cancel", "Cancel")}
          </Button>
          <ConfirmDialog
            body={t("prog.cancelConfirmBody", "The run stops before a plan is written. The case is kept and can be generated again.")}
            busy={cancelling}
            confirmLabel={t("prog.cancelConfirm", "Stop generation")}
            onCancel={() => setConfirmingCancel(false)}
            onConfirm={() => {
              setConfirmingCancel(false);
              void cancel();
            }}
            open={confirmingCancel && canCancel}
            title={t("prog.cancelConfirmTitle", "Stop this generation?")}
            tone="danger"
          />
        </div>
      </div>
      <Divider />

      <div className="flex flex-col px-5 py-6 sm:px-6 xl:min-h-0 xl:flex-1 xl:overflow-y-auto xl:[container-type:size]" data-progression-stage="">
        {/* FROM THE TOP. Centring the instrument in a tall panel left up to
            208 px of blank between the patient line and the ring (1920x1080);
            the ring follows the run's heading, and a tall outcome scrolls
            from its top. */}
        <div className="grid w-full grid-cols-1 justify-items-center gap-4">
        {/* DOCKED, THE RING AND WHAT IT SAYS SIT SIDE BY SIDE. Stacked under a
            ring sized to the stage, the notice slot, the legend, the newest
            event and the facts scrolled the stage inside itself by 27-144 px
            at 1280-1536 px wide (stage-budget); beside it they share its
            height. Stacked below xl, as before. */}
        <div className="grid w-full grid-cols-1 justify-items-center gap-4 xl:grid-cols-[auto_minmax(0,22rem)] xl:items-start xl:justify-center xl:gap-x-10" data-progression-body="">
          {/* THE RING FITS THE WINDOW, CLOCK INCLUDED. Docked (xl) the stage is
              a size container and the ring takes at most its height less its
              padding; stacked, the window less what stands above the ring. A
              fixed 52dvh put the ring's lower half and the clock below a
              1280x617 panel and out of a 911x512 window. */}
          <div className="w-full max-w-[min(25rem,calc(100dvh-17rem))] xl:w-[min(25rem,calc(100cqh-3rem))] xl:max-w-none" data-progression-instrument="">
            <GenerationDial
              beat={job?.server_time ?? job}
              center={
                <>
                  <strong aria-hidden="true" className="text-[clamp(2rem,11cqw,3.25rem)] leading-none font-bold tracking-tight text-foreground tabular-nums">
                    {countKnownHere ? `${doneCount}/${countedRows.length}` : "—"}
                  </strong>
                  <span aria-hidden="true" className="mt-1 text-[clamp(0.625rem,2.6cqw,0.75rem)] text-soft-foreground">
                    {clinicalStages ? clinicalStageCaption(t) : countKnown ? t("prog.dial.caption", "phases completed") : t("prog.countUnknown", "not reported")}
                  </span>
                  {/* Reserve the stage-name slot: changing label length must
                      not recenter the count and elapsed clock inside the dial. */}
                  <span className="mt-2 block min-h-[3lh] text-left text-[clamp(0.6875rem,3.2cqw,0.9375rem)] leading-snug font-medium text-balance text-foreground" data-progression-centre="">{centreLabel}</span>
                  {job ? (
                    <span className="mt-1 text-[clamp(0.6875rem,2.8cqw,0.8125rem)] text-muted-foreground tabular-nums" data-rg-clock="">
                      <span className="sr-only" data-rg-clock-label="">{t("prog.timeSinceRequest", "Time since request")} </span>
                      <span data-elapsed=""><ElapsedClock anchor={anchor} from={job.created_at || job.started_at} to={job.completed_at} /></span>
                    </span>
                  ) : null}
                </>
              }
              complete={producedPlan && hasCompleteGeneration(job?.generation_completion, job?.result)}
              done={doneCount}
              label={run.dialLabel}
              live={live}
              segments={rows}
              total={countedRows.length}
              validationFrom={rows.findIndex((row) => row.validation)}
            />
          </div>

          <div className="grid w-full justify-items-center gap-4 xl:justify-items-start">
            {/* The legend: the generation stages and the clinical-validation
                sector, each with its own count — never one percentage. */}
            {countKnownHere && rows.length ? (
              <ul className="m-0 flex list-none flex-wrap justify-center gap-2 p-0">
                <li>
                  <Tag className="gap-1.5 py-1">
                    <span aria-hidden="true" className="size-2 rounded-[2px] bg-primary" />
                    {run.dialGeneration}
                    <b className="font-semibold text-foreground tabular-nums">{tally(generationRows)}</b>
                  </Tag>
                </li>
                {validationRows.length ? (
                  <li>
                    <Tag className="gap-1.5 py-1">
                      <span aria-hidden="true" className="size-2 rounded-full ring-2 ring-primary ring-inset" />
                      {run.dialValidation}
                      <b className="font-semibold text-foreground tabular-nums">{tally(validationRows)}</b>
                    </Tag>
                  </li>
                ) : null}
              </ul>
            ) : null}

            {/* The newest event, one line. */}
            <p aria-live="off" className="m-0 flex min-h-6 max-w-full items-center justify-center gap-2 text-center text-paragraph-sm text-muted-foreground" data-progression-ticker="">
              {lastEvent ? (
                <>
                  <RiIcon className={cn("text-base", lastEvent.tone === "ok" ? "text-success" : lastEvent.tone === "stop" ? "text-warning-soft-foreground" : "text-primary")} name={lastEvent.tone === "ok" ? "checkbox-circle-line" : lastEvent.tone === "stop" ? "close-circle-line" : "play-circle-line"} />
                  <span className="shrink-0 text-paragraph-xs text-soft-foreground tabular-nums">{clock(lastEvent.iso)}</span>
                  <span className="min-w-0 text-foreground">{lastEvent.text}</span>
                </>
              ) : running && !job?.started_at ? (
                <span>{run.dialWaiting}</span>
              ) : running ? (
                <span>{stateLine}</span>
              ) : null}
            </p>

            {/* THE GLANCE (owner, 2026-10-25): while the written plan is checked,
                its counts and phase names for the doctor watching. The plan
                itself opens only when the check is done. */}
            {running && glance ? (
              <section aria-labelledby="gen-glance-title" className="grid w-full max-w-[22rem] gap-1 rounded-[10px] bg-bg px-3 py-2 ring-1 ring-line ring-inset" data-progression-glance="">
                <h3 className="m-0 text-label-sm text-foreground" id="gen-glance-title">{t("prog.glance.title", "Plan at a glance")}</h3>
                <p className="m-0 text-paragraph-sm text-foreground">
                  {[
                    counted(t, lang, "planPhaseCountLower", glance.phases),
                    glance.weeks ? counted(t, lang, "planUnitWeeks", glance.weeks) : null,
                    counted(t, lang, "planExerciseCountLower", glance.exercises),
                  ].filter(Boolean).join(" · ")}
                </p>
                {glance.names.length ? <p className="m-0 text-paragraph-xs text-muted-foreground">{glance.names.join(" · ")}</p> : null}
                <p className="m-0 text-paragraph-xs text-muted-foreground">{t("prog.glance.draft", "Draft, still being checked. The full plan opens when the check is done.")}</p>
              </section>
            ) : null}

            {/* Facts from the job row. */}
            {/* WHEN IT WAS REQUESTED IS NOT WHEN THIS ATTEMPT STARTED (R18,
                auditor 2026-10-09). `started_at` is the CURRENT attempt's
                start (generation-timing/1.0.0 current_attempt_started_at);
                the elapsed clock counts from the durable admission. Shown as
                one "Started" it put a third attempt's start beside a clock
                running from the request. Each fact now names what it is. */}
            {job && (requestedAt || attemptStartedAt || job.completed_at || resumed) ? (
              <ul className="m-0 flex list-none flex-wrap justify-center gap-2 p-0">
                {requestedAt ? (
                  <li data-run-fact="requested" data-run-fact-at={requestedAt}><Tag icon="calendar-schedule-line">{run.factRequested} <b className="font-semibold text-foreground tabular-nums">{clock(requestedAt)}</b></Tag></li>
                ) : null}
                {attemptStartedAt ? (
                  <li data-run-fact={laterAttempt ? "attempt" : "started"} data-run-fact-at={attemptStartedAt}><Tag icon="time-line">{laterAttempt ? run.factAttemptStarted : run.factStarted} <b className="font-semibold text-foreground tabular-nums">{clock(attemptStartedAt)}</b></Tag></li>
                ) : null}
                {job.completed_at ? (
                  <li><Tag icon="flag-2-line">{run.factFinished} <b className="font-semibold text-foreground tabular-nums">{clock(job.completed_at)}</b></Tag></li>
                ) : null}
                {resumed ? (
                  <li><StatusBadge icon="restart-line" status="warning">{run.factRecovered}</StatusBadge></li>
                ) : null}
              </ul>
            ) : null}

            {/* THE SERVER'S TIME LIMIT (OBS-01): its persisted deadline, counted
                against its own clock; never a promise of a plan. */}
            {job ? <GenerationDeadline deadlineAt={job.generation_deadline_at} anchor={anchor} running={running && read.kind !== "refused"} confirmed={read.kind === "ok"} /> : null}

            {/* Real stage durations once there are some. */}
            {timed.length ? (
              <figure className="m-0 grid w-full max-w-xl gap-2">
                <figcaption className="text-center text-paragraph-xs text-soft-foreground">{run.timingsLabel}</figcaption>
                <div aria-hidden="true" className="flex h-2 gap-0.5 overflow-hidden rounded-full">
                  {timed.map((row) => (
                    <span
                      className={cn("min-w-1 rounded-[2px] transition-[width] duration-500", row.validation ? "bg-primary" : "bg-primary/55")}
                      key={row.id}
                      style={{ width: `${Math.max(1.2, ((row.seconds ?? 0) / timedTotal) * 100)}%` }}
                      title={`${row.label} · ${row.time}`}
                    />
                  ))}
                </div>
                <p className="m-0 text-center text-paragraph-xs text-muted-foreground tabular-nums">
                  {longest.map((row) => `${row.label} ${row.time}`).join("  ·  ")}
                </p>
              </figure>
            ) : null}

            {/* WHILE A RUN IS LIVE THE SLOT KEEPS ITS HEIGHT. A notice the record
                earns mid-run (status unavailable, stalled, cancelling) used to
                arrive in an empty, zero-height slot and move the centred
                instrument (CLS 0.013-0.022 measured on the rebuilt screen, the
                same root d4639673 closed on the old one). Two small-alert lines
                are reserved: the longest notice wraps to two at the narrowest
                docked width. Once the run has settled the outcome leads the panel
                and the slot is not drawn.
                LAST, SO A NOTICE LONGER THAN THE RESERVATION MOVES NOTHING.
            BELOW THE DIAL, NOT ABOVE IT: above, the empty reservation put
                97-208 px of blank between the patient line and the ring and
                pushed the ring and its clock out of a 1280x617 window (the
                retired layout's bound is 48 px; runtime-live-progress-layout). */}
            {substate?.node || running ? (
              <div className={cn("grid w-full max-w-2xl content-start", running && "min-h-14")} data-progression-substate={substate?.kind ?? "settled"}>
                {substate?.node ?? null}
                {documentsNotAttached > 0 && running ? (
                  <Alert data-progression-documents-not-attached={String(documentsNotAttached)} role="status" size="small" status="warning" variant="lighter">
                    {counted(t, lang, "prog.documentsNotAttached", documentsNotAttached)}
                  </Alert>
                ) : null}
              </div>
            ) : (
              <span className="sr-only" data-progression-substate={substate?.kind ?? "settled"} />
            )}


          </div>
        </div>

        {/* THE OUTCOME: the reason, where it stopped, the one action, then the
            clinical detail the record carries. PLAN READY hands over by itself. */}
        {outcome ? (
          <div
            className={cn(
              /* Once the run has settled its outcome is what the doctor came for: it
                 leads the panel, and the ring below keeps the record of how. */
              "order-first grid w-full max-w-2xl gap-3 rounded-xl bg-surface-1 p-4 text-left text-paragraph-sm shadow-regular-xs ring-1 ring-line ring-inset",
              outcomeTone === "hold" && "ring-warning/40",
              outcomeTone === "ready" && "ring-success/40",
            )}
            data-progression-outcome={outcome.id}
            ref={outcomeRef as Ref<HTMLDivElement>}
            role={outcome.tone === "danger" ? "alert" : "status"}
            tabIndex={0}
          >
            <div className="flex flex-wrap items-center gap-2">
              <RiIcon
                className={cn("text-xl", outcomeTone === "ready" ? "text-success" : outcomeTone === "hold" ? "text-warning" : "text-soft-foreground")}
                name={outcomeTone === "ready" ? "checkbox-circle-fill" : outcomeTone === "hold" ? "error-warning-fill" : "close-circle-fill"}
              />
              <h3 className="text-label-md text-foreground">{t(outcome.name.key, outcome.name.fallback)}</h3>
            </div>
            <p className="m-0 text-foreground" data-outcome-body="">{outcomeBody}</p>
            {retryNote ? <p className="m-0 text-muted-foreground" role="status">{retryNote}</p> : null}
            {outcomeReason && outcomeReason.trim() !== outcomeBody.trim() ? <p className="m-0 text-muted-foreground" data-outcome-reason="">{outcomeReason}</p> : null}
            {!producedPlan ? (
              <p className="m-0 text-muted-foreground">
                {recordedStoppedWhere
                  ? fill(t("prog.stoppedIn", "Stopped in: {phase}"), { phase: recordedStoppedWhere })
                  : t("prog.stoppedUnnamed", "The record does not name the phase this run stopped in.")}
              </p>
            ) : null}
            {producedPlan ? null : recordedStoppedWhere ? null : outcome.unclassified ? (
              <p className="m-0 text-muted-foreground">{t("prog.unclassified", "The record does not classify this stop, so no next step is suggested for it.")}</p>
            ) : null}
            {!producedPlan ? <HeldDetail job={job as GenerationJob} outcome={outcome} lang={documentLangCode} t={t} /> : null}
            <div className="flex flex-wrap items-center gap-2 pt-1">
              {producedPlan && onSettled ? (
                <FancyButton data-outcome-action="open-plan" onClick={handOver}>
                  {t("prog.action.openPlan", "Open the plan")}
                  <RiIcon className="text-lg" name="arrow-right-line" />
                </FancyButton>
              ) : null}
              {outcome.id === "technical_failure" && job?.retryable === true ? (
                <>
                  {job.error_code === "CONTRACT_CHANGED" ? (
                    <p className="m-0 basis-full text-paragraph-xs text-muted-foreground">{t("prog.retry.fullRun", "Restarting will repeat the preparation from the beginning.")}</p>
                  ) : null}
                  <FancyButton data-outcome-action="retry" disabled={retrying} onClick={() => void retry()}>
                    <RiIcon className="text-lg" name="restart-line" />
                    {t("prog.action.retry", "Retry this generation")}
                  </FancyButton>
                </>
              ) : !producedPlan && (onLeave || onSettled) ? (
                <FancyButton data-outcome-action="back" onClick={() => (onLeave ? onLeave() : handOver())}>
                  <RiIcon className="text-lg" name="arrow-left-line" />
                  {/* A failure the server marked not retryable is not an
                      invitation to generate the same case again (M3). */}
                  {outcome.id === "technical_failure" && job?.retryable !== false
                    ? t("prog.action.backAndRetry", "Back to the case to generate again")
                    : t("prog.action.backToCase", "Back to the case")}
                </FancyButton>
              ) : null}
            </div>
          </div>
        ) : null}
        </div>
      </div>

      {/* The count's origin stays part of the nonvisual equivalent. */}
      <p className="sr-only">
        {clinicalStages ? clinicalStageCaption(t) : countKnown ? t("prog.dial.caption", "phases completed") : t("prog.countUnknown", "not reported")}
        {": "}
        <span className="plan-dial-count" data-dial-count="">{countKnownHere ? dialCount : t("prog.countUnknown", "not reported")}</span>
      </p>

      {watching ? (
        <p aria-live="polite" className="sr-only" role="status">
          {clinicalStages ? displayHeadline : stateLine}
        </p>
      ) : null}
    </ComposerShell>
  );
}

/* OPERATOR NOTES ARE KNOWN KINDS. The runner writes a finding about its own
   work as `kind: detail`, the kind with its underscores as spaces
   (candidate_runner.clinical_context_assessment, last branch). Only those
   kinds go behind the disclosure. The old test, any `word: ` or any
   `phases.N.`, also caught every contradiction (`{kind}: …`), every uncertain
   acute sign (`{rule_id}: …`) and every required input labelled with a plan
   path, and hid them from the doctor (final review M1). */
const OPERATOR_KINDS: ReadonlySet<string> = new Set([
  // the pipeline's own processing (candidate_pipeline.py)
  "fact_source_quote_aligned", "fact_source_quote_invalid", "unverifiable_facts_withheld",
  "evidence_queries_capped", "declared_language_mismatch", "verifier_omitted_claim",
  "unrepairable_claims_withheld", "unrepaired_claims_withheld", "repaired_claims_need_doctor_review",
  "unverified_claims_withheld", "wrong_output_script_withheld", "safety_section_awaiting_doctor",
  "undisclosed_empty_sections", "mixed_script_words_repaired",
  // technical and verification stops (policy/failure_policy.py FailureKind)
  "llm_timeout", "invalid_json", "local_runtime_failure", "missing_required_fields", "unknown_id_referenced",
  "unknown_privacy_classification", "claim_unverified", "evidence_unavailable", "repair_failed",
  "artifact_lineage_unavailable", "policy_bundle_unusable", "technical_recovery_exhausted", "dispatch_unresolved",
  "context_capacity", "provider_unavailable", "output_truncated", "evidence_source_unreachable",
  "registry_source_unreachable", "job_budget_boundary", "registry_binding_missing", "registry_pool_empty",
  "source_preparation_unresolved",
  // citation and catalogue checks (policy engine RULE_KINDS)
  "evidence_not_verified", "registry_id_invalid",
]);

function isOperatorNote(line: string): boolean {
  const at = line.indexOf(":");
  return at > 0 && OPERATOR_KINDS.has(line.slice(0, at).trim().toLowerCase().replace(/\s+/g, "_"));
}

/** Show clinical questions and findings. Operational diagnostics remain in
    the audit record, not in the doctor's workflow. */
type HeldDetailProps = {
  job: GenerationJob;
  outcome: ProgressionOutcome;
  lang: string | null;
  t: (key: string, fallback: string) => string;
};

export function HeldDetail(props: HeldDetailProps) {
  if (props.job.result?.presentation_format === "typed_assessment/1") {
    return <PlanDocumentLocale language={props.job.output_language}><ScopedHeldDetail {...props} /></PlanDocumentLocale>;
  }
  return <HeldDetailBody {...props} />;
}

function ScopedHeldDetail(props: HeldDetailProps) {
  const { t, lang } = useLanguage();
  return <HeldDetailBody {...props} t={t} lang={lang} />;
}

function HeldDetailBody({
  job,
  outcome,
  lang,
  t,
}: HeldDetailProps) {
  /* The three-layer runner writes this detail as its own English sentences
     and policy formulas (candidate_runner.py; it stamps `pipeline:
     "three-layer"` on the assessment), so it says it is English (final review
     I5). The incumbent writes in the clinician's or the patient's language,
     so an incumbent or legacy record keeps the plan language it always had. */
  const typed = job.result?.presentation_format === "typed_assessment/1";
  const detailLang = typed ? bcp47OfPlanLanguage(job.output_language) ?? undefined : (job.result as { pipeline?: unknown } | null | undefined)?.pipeline === "three-layer" ? "en" : lang ?? undefined;
  const evidence = heldEvidence(job);
  const reasons = evidence.reasonCodes
    .map((code) => ({ code, copy: escalationReasonCopy(code) }))
    .filter((entry) => entry.copy !== null);
  const clinical = evidence.groups
    .map((group) => ({ ...group, items: group.items.filter((line) => !isOperatorNote(line)) }))
    .filter((group) => group.items.length > 0);
  const required = clinical.filter((g) => g.labelKey === "prog.evidence.requiredInputs" || g.labelKey === "prog.evidence.conflicts");
  const rest = clinical.filter((g) => !required.includes(g));
  return (
    <div className="grid gap-3 rounded-lg bg-surface-2 p-3 text-paragraph-sm text-foreground ring-1 ring-line ring-inset [overflow-wrap:anywhere]" lang={detailLang} data-progression-detail={evidence.source} tabIndex={0} role="group" aria-label={t("prog.detailLabel", "What the record says about this outcome")}>
      {typed && job.result?.presentation_verification === "not_independently_verified" ? <p className="m-0 text-muted-foreground" data-presentation-verification="not_independently_verified">{t("planAssessmentNotIndependentlyVerified", "This assessment has not been independently verified.")}</p> : null}
      {reasons.map((entry) => (
        <p className="m-0" key={entry.code}>{t(entry.copy!.key, entry.copy!.fallback)}</p>
      ))}
      {evidence.holdReasons.map((reason, index) => (
        <p className="m-0" data-hold-reason={reason.code} key={`${reason.code}:${index}`}>
          {t(reason.messageKey, "") || t("prog.held.reasonUnstated", "The record does not name a reason for this stop.")}
          {reason.detail ? <> <span lang={detailLang}>{reason.detail}</span></> : null}
        </p>
      ))}
      {[...required, ...rest].map((group) => (
        <div className="grid gap-1.5" data-detail-group={group.labelKey} key={group.labelKey}>
          <h3 className="text-label-sm text-foreground">{t(group.labelKey, group.labelDefault)}</h3>
          <ul className="m-0 grid list-disc gap-1 pl-5 marker:text-soft-foreground">
            {group.items.map((item, index) => (
              <li data-detail-item="" key={`${group.labelKey}:${index}`} lang={detailLang}>{item}</li>
            ))}
          </ul>
        </div>
      ))}
      {evidence.source === "none" && !reasons.length && !outcome.reason ? (
        <p className="m-0 text-muted-foreground">{t("prog.held.reasonUnstated", "The record does not name a reason for this stop.")}</p>
      ) : null}
      {/* No assessment group rendered (no assessment, or a C4 hold with reasons
          only): say the record carries nothing more, never imply no danger. */}
      {!required.length && !rest.length ? (
        <p className="m-0 text-muted-foreground">
          {outcome.id === "technical_failure"
            ? t("prog.failure.noAssessment", "No further clinical findings are available here.")
            : t("prog.held.noEvidence", "No further clinical details are included in this record.")}
        </p>
      ) : null}
      {typed && job.result?.source_provenance ? <details className="grid gap-2" data-progression-source="">
        <summary className="min-h-10 cursor-pointer text-label-sm text-primary" data-disclosure-toggle="">{t("planOriginalAssessmentSource", "Original assessment source")}</summary>
        <p className="m-0 text-paragraph-xs text-muted-foreground">{t("planOriginalAssessmentSourceNote", "Original source text may use another language. It is provenance, not an additional generated recommendation.")}</p>
        <pre className="m-0 max-h-64 overflow-auto rounded-md bg-surface-1 p-3 text-paragraph-xs whitespace-pre-wrap ring-1 ring-line ring-inset" lang="">{JSON.stringify(job.result.source_provenance, null, 2)}</pre>
      </details> : null}
    </div>
  );
}
