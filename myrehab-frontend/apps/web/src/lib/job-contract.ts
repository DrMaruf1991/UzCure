/**
 * The generation job record and the replies around it, as contracts C3-C8 of
 * the rehabilitation-generation program state them (myrehab-backend
 * docs/superpowers/plans/2026-09-12-rehab-generation-program.md).
 *
 * Fields a pre-contract backend (be70c935) omits are optional, and its phase
 * row is typed beside the C3 one, so one screen renders both vocabularies
 * until P1-T13 retires the old one.
 */

import type { PlanReview, GenerationTiming } from './plan-review-contract';
import type { GenerationCompletion } from './generation-completion';

/** Every status a job row may hold: the v2 engine's models/plan_generation_job.py
    JOB_STATUSES (pinned by e2e/progression-phase-contract.spec.ts). */
export const JOB_STATUSES = [
  "queued", "running", "succeeded", "approving", "approved", "rejected", "needs_clinician_input", "failed", "cancelled",
] as const;
export type JobStatus = (typeof JOB_STATUSES)[number];

/** C3 `progress_step` values, in the server's order: the v2 engine's
    domain/progress_steps.py PROGRESS_STEPS. Pinned to that file by
    e2e/progression-phase-contract.spec.ts, which reads it with Python. */
export const PROGRESS_STEPS = [
  "queued", "waiting_for_capacity", "waiting_for_ai_service",
  "prepare_case", "assess_patient_context", "check_readiness", "match_exercises", "retrieve_evidence",
  "author_grounded_rehabilitation_plan", "author_complete_plan_single_request", "validate_prescriptions", "verify_complete_artifact",
  "repair_rejected_artifact_paths", "recheck_repaired_artifact_paths", "bind_demonstrations", "prepare_review",
  "awaiting_restart", "resuming_after_restart", "presentations_incomplete", "done",
] as const;
export type ProgressStep = (typeof PROGRESS_STEPS)[number];

export type PhaseId = "understanding" | "constructing" | "verifying";
export type PhaseState = "pending" | "active" | "done" | "failed" | "skipped";
/** C3: always three, in this order, computed server-side from the durable timeline. */
export type JobPhase = { id: PhaseId; state: PhaseState; started_at: string | null; completed_at: string | null };
/** Before C3: progress_steps.phases_reached and CandidateOutcome.phases() rows. */
export type LegacyPhaseRow = { id: string; state: string; label_key?: string; label_default?: string; index?: number; physical_calls?: number };

/** One stage of the run as the durable call ledger records it (unchanged by C3). */
export type StageTiming = {
  stage: string;
  state: "complete" | "running" | "failed" | "unknown";
  started_at: string | null;
  ended_at: string | null;
  seconds: number | null;
  /** Clinical elapsed time through accepted cancellation; raw seconds remain accounting. */
  workflow_seconds?: number | null;
  calls: number;
};

/** Optional durable clinical-event projection. Historical jobs omit it. */
export type ClinicalStage = {
  id: string;
  state: "pending" | "active" | "done" | "failed" | "stopped" | "skipped";
  /** A stage this run's strategy did not perform names the stage that replaced it
   *  (engine clinical_stages, single_llm experiment); "skipped" with no started_at. */
  replaced_by?: string | null;
  started_at: string | null;
  completed_at: string | null;
  /** Durable attempt segments; gaps between retries are not active work. */
  active_intervals?: { started_at: string; completed_at: string | null; state?: string; start_event_id?: string; end_event_id?: string | null }[] | null;
  timing_complete?: boolean | null;
  active_seconds?: number | null;
  label_key?: string | null;
  label_default?: string | null;
};

/** C4: why a run was held for a clinician. `message_key` is a corpus key. */
export type HoldReason = { code: string; message_key: string; detail?: string | null };
export type ClinicalHold = { kind: "clinical"; reasons: HoldReason[] };
/** C4: a verification finding inside a produced plan, for the doctor to decide.
    The program names the codes but not the row; this row is what P1-T9 must emit. */
export type PlanFinding = { finding_id: string; code: string; claim_path?: string | null; message_key?: string | null; detail?: string | null; subject?: string | null; subject_source?: "case" | "plan" | "evidence" | "" | null;
  /** The subject's language as the server states it for this view (engine present_finding_subjects): the view's language when the subject was presented from the view's own leaf, "en" when an English plan-origin subject stayed English; absent when the record cannot say. */
  subject_language?: string | null };

/** Today's classes (generation_episode.class_for_code). C3 keeps them unchanged;
    the clinical-vs-technical outcome is `outcome_kind`, never this field. */
export type FailureClass = "transient" | "validation" | "clinical" | "data";
/** C3: which kind of stop a settled job is. */
export type OutcomeKind = "clinical" | "technical";

export type JobResult = Record<string, unknown> & { hold?: ClinicalHold; findings?: PlanFinding[] };

export type JobWaitState = {
  code: string;
  hold_class: "operator_hold" | "internal" | "transient";
  heals_by_waiting: boolean;
  waits: number;
  retry_at?: string | null;
  authority?: { refused_at: string; source?: string | null; reasons: string[] } | null;
};

export type JobRecord = {
  job_id: string;
  status: JobStatus;
  progress_step: string;
  generation_completion?: GenerationCompletion | null;
  configuration_hold?: "clinical_policy_approval_required" | null;
  /** Why a queued job waits (v2 jobs/ai_service_wait.wait_state). Codes only.
   * `operator_hold`: only an administrator ends it; waiting never heals it. */
  wait?: JobWaitState | null;
  phases?: JobPhase[] | LegacyPhaseRow[] | null;
  /** While a running job checks its written plan: counts and phase names from it
   *  (engine draft_glance.py); read through readDraftGlance. Never the plan. */
  draft_glance?: { phases: number; weeks: number | null; exercises: number; phase_names: Record<string, string>[] } | null;
  stage_timeline?: StageTiming[] | null;
  clinical_stages?: ClinicalStage[] | null;
  /** C3: server time when the record was read. */
  server_time?: string | null;
  /** The run's deadline, persisted at submission and never moved by a claim or
   *  a retry (engine job_deadline.py); the server owns it, the screen reads it. */
  generation_deadline_at?: string | null;
  /** C3: the server's suggested next poll delay; absent once terminal. */
  poll_after_ms?: number | null;
  failure_class?: FailureClass | null;
  /** C3: clinical (a hold) or technical (a failure); null while the job can still move. */
  outcome_kind?: OutcomeKind | null;
  /** Persisted terminal outcome (engine 79d4fce, contract 9426b30). */
  outcome?: "completed_four_language" | "draft_incomplete" | "stopped_technical" | null;
  /** The generation strategy the job ran under (engine generation_strategy.py):
   *  "three_stage" (production) or "single_llm" (staging experiment). Absent on older rows. */
  generation_strategy?: "three_stage" | "single_llm" | null;
  /** The vendor decision of the generation (engine provider_selection.py): the
   *  vendor the owner configured, the vendor that served this job, and why they
   *  differ when they do. Null for a job that never reached a worker or predates the record. */
  provider_selection?: {
    configured: string;
    effective: string;
    reason: "primary_available" | "primary_schema_ineligible" | "primary_models_unavailable";
    substituted: boolean;
    stage_problems?: Record<string, string[]>;
    decided_at?: string;
  } | null;
  /** The post-job watchdog's durable verdict (engine watchdog_audit.py): deterministic
   *  checks over the job's own persisted records, no provider call. `release: "BLOCK"`
   *  is the WATCHDOG_BLOCK approval refusal. Null until the audit ran. */
  watchdog?: {
    contract_version: string;
    audited_at: string;
    release: "BLOCK" | "CLEAR";
    blocking: number;
    attention?: number;
    verdicts?: { check: string; severity: "BLOCK" | "ATTENTION" | "INFO"; detail?: string; evidence?: string[]; issue_key: string }[];
    issue_keys?: string[];
    gaps?: string[];
    source?: string;
    revision?: number;
    /** The build that wrote the job row (engine runtime_identity): every verdict names it. */
    engine_commit?: string | null;
    image_id?: string | null;
    summary_written?: boolean | null;
  } | null;
  /** C3: whether POST /jobs/{id}/retry may continue this job (C5). */
  retryable?: boolean | null;
  error_code?: string | null;
  error_message?: string | null;
  patient_id?: number | null;
  verdict?: string | null;
  is_actionable?: boolean | null;
  episode_status?: "open" | "superseded" | "cancelled" | "accepted" | "exhausted" | "unavailable" | null;
  escalation_level?: string | null;
  escalation_reasons?: Array<string | Record<string, unknown>> | null;
  liveness?: "live" | "stuck" | "terminal" | "unknown";
  heartbeat_age_seconds?: number | null;
  attempt_count?: number;
  output_language?: string | null;
  edit_count?: number;
  /** Optional until the backend deploys plan-review/1.0.0. Validate with
   * readPlanReview before using any readiness, task or exercise semantics. */
  review?: PlanReview | null;
  timing?: GenerationTiming | null;
  has_original_result?: boolean;
  result?: JobResult | null;
  created_at?: string | null;
  started_at?: string | null;
  completed_at?: string | null;
  /** Additive delivery state (api:doctor-delivery-state): the plan's own status and delivery
   *  time, so a doctor reopening a delivered job is not offered a second delivery. */
  plan_status?: string | null;
  delivered_at?: string | null;
};

/** POST /plans/jobs (v2 api/schemas.py JobEnqueuedResponse): 202 new or
    replayed; 200 when it joined the patient's active job (C6, `joined`) or when
    an identical earlier request's plan answers it with no new run (C-C4,
    `reused`; the doctor's Regenerate sends `regenerate: true`).
    `documents_not_attached`: attachment ids left out of this generation
    (NEVER-FAIL d34); the plan names them again as Doctor Attention. */
export type JobEnqueued = {
  job_id: string;
  status: JobStatus;
  replayed?: boolean;
  joined?: boolean;
  reused?: boolean;
  documents_not_attached?: number[];
};
/** C7: POST /plans/jobs/{id}/approve-activate and GET /plans/jobs/{id}/activation. */
export type ActivationReceipt = {
  job_id: string; plan_id: number; patient_id: number; status: "delivered"; version_number: number;
  reviewed_edit_count: number; activated_edit_count: number; approved_at: string; delivered_at: string;
  visibility_max_phase: number; output_language: (typeof RECEIPT_LANGUAGES)[number]; replayed: boolean;
};
/** C8: POST /plans/jobs/{id}/media/preview (media_service.preview_description). */
export type MediaPreview = {
  asset_id: string; preview_token: string; preview_path: string; exercise_path: string; patient_id: number;
  edit_count: number; content_type: string; content_size: number; expires_at: string;
  segment?: { start_seconds: number; end_seconds: number } | null;
  registry_candidate?: {
    candidate_id: string; association_id: number; source_registry_id: string; source_exercise_version: number;
    asset_id: string; content_sha256: string; review_state: 'approved'; target_match: 'doctor_confirmation_required';
  };
};
/** C8: POST /plans/jobs/{id}/media/{asset_id}/confirm (media_service.confirm_preview). */
export type MediaConfirmed = {
  job_id: string; patient_id: number; edit_count: number; asset_id: string; exercise_path: string;
  video_url: string; status: "confirmed"; replayed: boolean;
};

const STATUS_SET: ReadonlySet<string> = new Set(JOB_STATUSES);
const isObject = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === "object" && !Array.isArray(value);

/** What a reader of GET /plans/jobs/{id} already knows and must not see contradicted. */
export type JobReadExpectation = {
  /** The revision (edit_count) the screen has already shown or is waiting for: an older one is a stale read. */
  minRevision?: number;
  /** A read that must carry a plan body (a revision read-back after an edit). */
  requireResult?: boolean;
};

const isRevision = (value: unknown): value is number => typeof value === "number" && Number.isInteger(value) && value >= 0;

/** THE ONE DECODER FOR EVERY READ OF A JOB (R10, auditor 2026-10-09). The
 *  record this screen asked for, or null: a body naming another job, another
 *  patient, an unknown status, a malformed identity/revision/body field, or a
 *  revision older than the screen already holds is never adopted. The first
 *  read of the review screen used to cast the JSON while the poll validated it,
 *  so a wrong job or patient could be shown and then acted on. */
export function readJobRecord(body: unknown, jobId: string, patientId?: number | null, expect: JobReadExpectation = {}): JobRecord | null {
  if (!isObject(body) || body.job_id !== jobId) return null;
  if (typeof body.status !== "string" || !STATUS_SET.has(body.status) || typeof body.progress_step !== "string") return null;
  if (body.patient_id != null && !(typeof body.patient_id === "number" && Number.isInteger(body.patient_id) && body.patient_id > 0)) return null;
  if (patientId != null && body.patient_id !== patientId) return null;
  if (body.outcome != null && (typeof body.outcome !== "string" || !["completed_four_language", "draft_incomplete", "stopped_technical"].includes(body.outcome))) return null;
  if (body.edit_count !== undefined && !isRevision(body.edit_count)) return null;
  if (body.result != null && !isObject(body.result)) return null;
  if (body.review != null && !isObject(body.review)) return null;
  if (expect.minRevision !== undefined && !(isRevision(body.edit_count) && body.edit_count >= expect.minRevision)) return null;
  if (expect.requireResult && !isObject(body.result)) return null;
  return body as JobRecord;
}

/** A generation receipt: 202 (new or replayed) or 200 (C6 joined, or C-C4 reused). */
export function readEnqueued(body: unknown, httpStatus: number): JobEnqueued | null {
  if (httpStatus !== 202 && httpStatus !== 200) return null;
  if (!isObject(body) || typeof body.job_id !== "string" || !body.job_id.trim()) return null;
  if (typeof body.status !== "string" || !STATUS_SET.has(body.status)) return null;
  for (const flag of ["replayed", "joined", "reused"] as const) {
    if (body[flag] !== undefined && typeof body[flag] !== "boolean") return null;
  }
  const unattached = body.documents_not_attached;
  if (unattached !== undefined && !(Array.isArray(unattached) && unattached.every((id) => Number.isInteger(id)))) return null;
  /* v2 answers 200 for exactly two things (routes.py enqueue_plan_job): a
     join of the patient's running generation and a reuse of the plan an
     identical request already produced. A 200 that claims neither is not a
     receipt this client can interpret. */
  if (httpStatus === 200 && body.joined !== true && body.reused !== true) return null;
  return body as JobEnqueued;
}

/* A datetime as the server writes it (Python datetime.isoformat(): with or
   without a UTC offset, optional fractional seconds) that is a real instant. */
const ISO_DATETIME = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2})(?:\.\d{1,9})?)?(?:Z|([+-])(\d{2}):(\d{2}))?$/;
/* A REAL CALENDAR INSTANT (ASTRA-04). Date.parse normalizes 2026-02-30 to
   March 2 instead of refusing it, so every field is checked against the
   calendar itself: the month has that day (leap years included), the clock
   and the offset are in range. */
const isInstant = (value: unknown): value is string => {
  if (typeof value !== "string") return false;
  const match = ISO_DATETIME.exec(value);
  if (!match) return false;
  const [, year, month, day, hour, minute, second = "0", , offsetHours = "0", offsetMinutes = "0"] = match;
  const y = Number(year), m = Number(month), d = Number(day);
  const daysInMonth = new Date(Date.UTC(y, m, 0)).getUTCDate();
  return m >= 1 && m <= 12 && d >= 1 && d <= daysInMonth
    && Number(hour) <= 23 && Number(minute) <= 59 && Number(second) <= 59
    && Number(offsetHours) <= 23 && Number(offsetMinutes) <= 59
    && Number.isFinite(Date.parse(value));
};
const isCount = (value: unknown): value is number => typeof value === "number" && Number.isInteger(value) && value >= 0;
/** The languages a delivered plan is written in (rec-engine api/schemas.py
    ApproveActivateResponse.output_language; activate_use_case.RECEIPT_LANGUAGES). */
export const RECEIPT_LANGUAGES = ["en", "ru", "uz", "uz-cyrl"] as const;

/**
 * An activation receipt for exactly this job and patient, delivered, or null.
 *
 * THE WHOLE CONTRACT, NOT ITS IDENTITY ONLY (independent audit ASTRA-04,
 * 2026-10-09). The server answers POST /plans/jobs/{id}/approve-activate and
 * GET /plans/jobs/{id}/activation with ApproveActivateResponse (rec-engine and
 * rec-host api/schemas.py), every field required: job_id, plan_id, patient_id,
 * status "delivered", version_number, reviewed_edit_count, activated_edit_count,
 * approved_at, delivered_at, visibility_max_phase, output_language, replayed.
 * The decoder accepted a body with no revision and "not-a-date" timestamps, and
 * the review gate then announced delivery and wrote an undefined edit_count.
 * A receipt that is not the whole contract is not proof of activation: the
 * screen says activation could not be confirmed instead.
 *
 * `expectedEditCount`: on the approval itself, the revision the doctor
 * approved; the server records it as reviewed_edit_count, so a receipt for any
 * other revision is not the answer to this approval.
 *
 * DELIVERY IS BOUND TO THE REVIEWED REVISION (ASTRA-04). The engine defines
 * the relationship: approval refuses a stale revision and records the
 * doctor's review with counts_as_edit=False (approval_use_case.py), so the
 * activated revision IS the reviewed revision, and the engine refuses any
 * receipt that says otherwise (activate_use_case.receipt_contract_problem).
 * A receipt whose activated_edit_count differs, below or above, names the
 * delivery of some other plan. Timestamps must be real calendar instants and
 * output_language one of the plan languages.
 */
export function readActivationReceipt(body: unknown, jobId: string, patientId: number, expectedEditCount?: number): ActivationReceipt | null {
  if (!isObject(body) || body.job_id !== jobId || body.patient_id !== patientId || body.status !== "delivered") return null;
  if (typeof body.plan_id !== "number" || !Number.isInteger(body.plan_id) || body.plan_id <= 0) return null;
  if (typeof body.version_number !== "number" || !Number.isFinite(body.version_number) || body.version_number <= 0) return null;
  if (!isCount(body.reviewed_edit_count) || !isCount(body.activated_edit_count)) return null;
  if (body.activated_edit_count !== body.reviewed_edit_count) return null;
  if (expectedEditCount !== undefined && body.reviewed_edit_count !== expectedEditCount) return null;
  if (!isInstant(body.approved_at) || !isInstant(body.delivered_at)) return null;
  if (typeof body.visibility_max_phase !== "number" || !Number.isInteger(body.visibility_max_phase) || body.visibility_max_phase < 1) return null;
  if (typeof body.output_language !== "string" || !(RECEIPT_LANGUAGES as readonly string[]).includes(body.output_language)) return null;
  if (typeof body.replayed !== "boolean") return null;
  return body as ActivationReceipt;
}
