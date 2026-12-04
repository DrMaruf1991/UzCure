/**
 * The terminal states a generation can end in, and what the record carries for each.
 *
 *   PLAN READY FOR REVIEW      a plan exists (whatever it flags: an escalated
 *                              plan's reasons are listed in its review column,
 *                              so the doctor is never stopped short of the plan)
 *   STOPPED BEFORE A PLAN      the server wrote no plan and names why; the
 *                              doctor goes back to the case (internal id
 *                              clinical_review_required)
 *   GENERATION HELD            a rule declined to write a plan
 *   TECHNICAL FAILURE          the work could not be completed
 *
 * A saved draft with incomplete presentations is explicitly PLAN INCOMPLETE;
 * it remains accessible without claiming that generation is complete.
 *
 * WHAT DECIDES, AND WHY IT IS NOT `failure_class` ALONE
 * `failure_class` is computed by `generation_episode.class_for_code` and is
 * NULL for any code that map has never heard of — and `CANDIDATE_HELD`, the
 * code the three-layer pipeline raises for every hold it makes
 * (candidate_runner.py:107), is exactly such a code. Resolving on the class
 * alone would present every hold the candidate makes as an unexplained stop.
 * So the code family decides first, the class second, and an unrecognised stop
 * is reported as unclassified rather than diagnosed.
 *
 * WHY A CANCELLATION IS A HOLD AND NOT A FAILURE
 * `job_repo.cancel` writes no error code and no class. Calling it a technical
 * failure told a doctor who had just pressed Cancel that the system had
 * broken; that regression is on the record and must not come back. It is a
 * decision that stopped the run before a plan existed, which is what HELD
 * means, and the reason line names whose decision it was.
 */
import { hasCompleteGeneration } from "@/lib/generation-completion";
import { planFailureClass, planFailureCopy, type PlanFailureCopy } from "@/lib/plan-failures";

export type ProgressionOutcomeId =
  | "plan_ready"
  | "plan_incomplete"
  | "clinical_review_required"
  | "generation_held"
  | "technical_failure";

/** The record fields this resolver reads. Nothing else is consulted. */
export type OutcomeRecord = {
  generation_completion?: unknown;
  status?: string | null;
  progress_step?: string | null;
  verdict?: string | null;
  escalation_level?: string | null;
  escalation_reasons?: Array<string | Record<string, unknown>> | null;
  failure_class?: string | null;
  /** C3: which kind of stop this is. Read before failure_class or the code. */
  outcome_kind?: string | null;
  /** The persisted terminal outcome (engine generation_outcome.py, 79d4fce/9426b30); null while not settled. */
  outcome?: "completed_four_language" | "draft_incomplete" | "stopped_technical" | null;
  error_code?: string | null;
  error_message?: string | null;
  /** The record's retry verdict (plan_generation_jobs.retryable): the sentence never contradicts it. */
  retryable?: boolean | null;
  attempt_count?: number;
  result?: Record<string, unknown> | null;
};

export type ProgressionOutcome = {
  /** True when the terminal state is the clinic's own cancellation, not a safety hold. */
  cancelled?: boolean;
  id: ProgressionOutcomeId;
  /** 'held' — a decision stopped the run. 'danger' — the system could not
      finish. 'ready' — a plan is waiting. */
  tone: "ready" | "held" | "danger";
  name: PlanFailureCopy;
  body: PlanFailureCopy;
  /** The reason the record itself gives, when it gives one. */
  reason: PlanFailureCopy | null;
  /** The record's own code, so an unclassified stop can still be reported. */
  code: string | null;
  /** True when nothing in the record classifies this stop. */
  unclassified: boolean;
};

const NAME: Readonly<Record<ProgressionOutcomeId, PlanFailureCopy>> = {
  plan_incomplete: { key: "prog.state.planIncomplete", fallback: "Draft saved · languages incomplete" },
  plan_ready: { key: "prog.state.planReady", fallback: "Plan ready for review" },
  clinical_review_required: {
    key: "prog.state.clinicalReviewRequired",
    fallback: "Stopped before a plan was written",
  },
  generation_held: { key: "prog.state.generationHeld", fallback: "Generation held" },
  technical_failure: { key: "prog.state.technicalFailure", fallback: "Plan not completed" },
};

/** A technical stop whose draft was saved: still a technical failure, named as the saved draft. */
const DRAFT_TECHNICAL_STOP_NAME: PlanFailureCopy = {
  key: "prog.state.draftTechnicalStop",
  fallback: "Draft saved · stopped for a technical reason",
};
const DRAFT_TECHNICAL_STOP_BODY: PlanFailureCopy = {
  key: "prog.state.draftTechnicalStopBody",
  fallback: "No verified plan was generated, for a technical reason. The saved draft names the cause; write the plan yourself or start a new generation.",
};

const BODY: Readonly<Record<ProgressionOutcomeId, PlanFailureCopy>> = {
  plan_incomplete: {
    key: "prog.state.planIncompleteBody",
    fallback: "The saved draft is available for review. Some language versions are not verified, so generation is not complete.",
  },
  plan_ready: {
    key: "prog.state.planReadyBody",
    fallback: "The saved plan is available for your review.",
  },
  clinical_review_required: {
    key: "prog.state.clinicalReviewRequiredBody",
    fallback: "The system will not settle this case on its own and is asking you to decide.",
  },
  generation_held: {
    key: "prog.state.generationHeldBody",
    fallback: "Preparation stopped before a verified plan was ready.",
  },
  technical_failure: {
    key: "prog.state.technicalFailureBody",
    fallback: "A verified plan is not available for review.",
  },
};

/**
 * The same stop, without the second sentence, for the branch that reached this
 * name because NOTHING classified it.
 *
 * "This says nothing about the patient" is earned when the record says what
 * went wrong and the answer is our machinery: a provider outage, a deadline, a
 * truncated answer, an isolation fault. It is not earned when the record is
 * silent. `class_for_code` returns None for any code `_CODE_TO_CLASS` has never
 * heard of, and `UNEXPECTED_ERROR` is exactly such a code — 8 of the 62 jobs on
 * this stack carry it with `failure_class` null, and every one of the 8 crashed
 * inside `safety_interpretation`, `safety_evidence` or `evidence`, which are
 * the stages that read the patient. Nobody has established those stops say
 * nothing about the patient.
 *
 * The structural case is worse than the measured one: every hold code outside
 * `_CODE_TO_CLASS` arrives here with a null class, and the only thing catching
 * them is the hand-mirrored HELD_FAMILIES list above. The next hold code the
 * backend adds lands in this branch, and it must not tell a doctor that a
 * clinical hold is not about their patient. So the second sentence is withheld
 * exactly where the remedy line already is, and the screen says the record does
 * not classify the stop instead.
 */
const BODY_UNCLASSIFIED: PlanFailureCopy = {
  key: "prog.state.technicalFailureBodyUnclassified",
  fallback: "A verified plan is not available for review.",
};

/** A cancellation is the clinic's own decision. The generic HELD body said a
    rule stopped it and "Nothing was saved" — over a durable cancelled job row
    and a kept case draft (Astra challenge 2026-09-05). */
const BODY_CANCELLED: PlanFailureCopy = {
  key: "prog.state.cancelledBody",
  fallback: "This generation was stopped before a plan was written. The case is kept, and can be generated again.",
};

/**
 * Stop codes that are a DECISION rather than a fault.
 *
 * Families, matched before the qualifying reason, the way `class_for_code`
 * partitions on ':'. `CANDIDATE_HELD` is here because the backend classifies
 * it as nothing at all; the rest mirror the `clinical` and record-precondition
 * codes in `generation_episode._CODE_TO_CLASS`.
 */
const HELD_FAMILIES: ReadonlySet<string> = new Set([
  "SAFETY_BLOCKED",
  "SAFETY_INTERPRETATION_BLOCKED",
  "LATERALITY_MISMATCH",
  "CLAIM_EVIDENCE_BLOCKED",
  "EVIDENCE_VERIFICATION_FAILED",
  "CANDIDATE_HELD",
  // Record preconditions. The generation was declined by a rule about the
  // record, and the record is where the answer is.
  "PLAN_LIMIT_EXCEEDED",
  "GENERATION_COOLDOWN",
  "PATIENT_NOT_FOUND",
]);

/**
 * A fault in OUR isolation, never a statement about this patient.
 *
 * `TENANCY_VIOLATION` carries the `data` class, and every other `data` code is
 * a record precondition the doctor can act on. Presenting an isolation fault
 * as though the patient record needed fixing would assert something untrue.
 * resolveOutcome reads these families before the `data` class, on C3 records
 * and older ones alike.
 */
const TECHNICAL_FAMILIES: ReadonlySet<string> = new Set(["TENANCY_VIOLATION", "CANDIDATE_TECHNICAL_FAILURE"]);

/** The three-layer pipeline's failure kinds that failure_policy.py resolves to
    TECHNICAL_FAILURE. They arrive as `CANDIDATE_HELD:<kind>` like every other
    kind, and must not be shown as a clinical hold. */
const TECHNICAL_CANDIDATE_KINDS: ReadonlySet<string> = new Set([
  "llm_timeout",
  "invalid_json",
  "missing_required_fields",
  "artifact_lineage_unavailable",
  "policy_bundle_unusable",
  "unknown_id_referenced",
]);

function family(code: string | null | undefined): string {
  return (code || "").trim().toUpperCase().split(":", 1)[0];
}

/** The reason component of a qualified code, e.g. `acute_risk_unresolved`. */
export function stopReason(code: string | null | undefined): string | null {
  const raw = (code || "").trim();
  const at = raw.indexOf(":");
  return at > 0 ? raw.slice(at + 1).trim().toLowerCase() || null : null;
}

/**
 * The three-layer pipeline's own hold reasons, in clinician words.
 *
 * `CandidateHeld` is raised as `CANDIDATE_HELD:{detail}` where the detail is a
 * `policy/failure_policy.py::FailureKind` value, or the disposition when the
 * run held with no named failure. These are the reasons the server gives; they
 * are translated, never rewritten, and `acute_risk_unresolved` — a hold on
 * acute instability — is one of them.
 */
const CANDIDATE_HOLD_REASONS: Readonly<Record<string, PlanFailureCopy>> = {
  /* The server's own message_key (candidate_runner.py), so it stays: the
     deployed API still holds on it and stored jobs carry it. It says what THAT
     run did; generating again is not gated on resolving the problem first
     (FE-6): an acute concern is reviewed by the doctor before activation. */
  acute_risk_unresolved: {
    key: "prog.held.acuteRiskUnresolved",
    fallback:
      "An acute risk this case raises was not resolved, so this run wrote no plan. Review "
      + "the acute concern in the record; when you generate again, nothing reaches the "
      + "patient until you record that activation is permitted.",
  },
  claim_unverified: {
    key: "prog.held.claimUnverified",
    fallback:
      "Independent verification could not confirm part of the draft, so the plan "
      + "was not delivered.",
  },
  verifier_omitted_claim: {
    key: "prog.held.verifierOmittedClaim",
    fallback:
      "Part of the draft was not checked. The plan is not ready for review.",
  },
  repair_failed: {
    key: "prog.held.repairFailed",
    fallback:
      "A rejected part of the draft was corrected once and still did not pass, so the "
      + "plan was held.",
  },
  evidence_unavailable: {
    key: "prog.held.evidenceUnavailable",
    fallback:
      "Every required evidence question came back empty, so the plan was held rather "
      + "than written on no literature at all.",
  },
  unknown_id_referenced: {
    key: "prog.held.unknownIdReferenced",
    fallback:
      "A cited source or exercise could not be confirmed. No verified plan is available.",
  },
  author_abstained: {
    key: "prog.held.authorAbstained",
    fallback:
      "The plan author declined to write a plan for this case as recorded, so none was "
      + "delivered. Complete or correct the case history, then generate again.",
  },
  required_fact_missing: {
    key: "prog.held.requiredFactMissing",
    fallback:
      "A fact this case cannot be planned without is missing from the record, so no plan "
      + "was written. Add it to the case history, then generate again.",
  },
  unknown_privacy_classification: {
    key: "prog.held.unknownPrivacy",
    fallback:
      "Patient information could not be handled safely, so preparation stopped. Contact your clinic administrator.",
  },
  // The pipeline's TECHNICAL kinds (failure_policy.py → TECHNICAL_FAILURE).
  // They travel under the same CANDIDATE_HELD code family, so they are named
  // here and classified as technical failures below — a provider timeout is
  // not a clinical hold (Astra challenge 2026-09-05).
  llm_timeout: {
    key: "prog.held.llmTimeout",
    fallback: "Preparing the plan took too long and stopped before completion. No verified plan is available.",
  },
  invalid_json: {
    key: "prog.held.invalidJson",
    fallback: "Part of the plan could not be completed. No verified plan is available.",
  },
  missing_required_fields: {
    key: "prog.held.missingRequiredFields",
    fallback: "Part of the plan could not be completed. No verified plan is available.",
  },
  artifact_lineage_unavailable: {
    key: "prog.held.lineageUnavailable",
    fallback: "The plan could not be saved with its required review history. Contact your clinic administrator.",
  },
  policy_bundle_unusable: {
    key: "prog.held.policyBundleUnusable",
    fallback: "Plan preparation is unavailable. Contact your clinic administrator.",
  },
  hold: {
    key: "prog.held.policyHold",
    fallback: "Clinical policy held this case rather than allowing a plan to be written.",
  },
  block: {
    key: "prog.held.policyBlock",
    fallback: "Clinical policy blocked this case, so no rehabilitation plan was written.",
  },
};

/** A cancellation is the clinician's own decision, and says so. */
const CANCELLED_REASON: PlanFailureCopy = {
  key: "prog.held.cancelled",
  fallback: "This generation was cancelled from this clinic before it finished.",
};

/**
 * The reason the record gives for a stop, in the doctor's language.
 *
 * `planFailureCopy` already carries every incumbent code in four languages,
 * including the qualified safety-interpretation reasons — of which
 * `immediate_clinical_review_required` is the acute one. The candidate's own
 * reasons are resolved here because its code family is unknown to that table.
 */
export function stopReasonCopy(
  status: string | null | undefined,
  code: string | null | undefined,
  retryable?: boolean | null,
): PlanFailureCopy | null {
  if ((status || "").trim() === "cancelled") return CANCELLED_REASON;
  if (family(code) === "CANDIDATE_TECHNICAL_FAILURE") {
    const reason = stopReason(code);
    if (reason === "unknown_id_referenced") return {
      key: "prog.failure.unknownSource",
      fallback: "A cited source or exercise could not be confirmed. No verified plan is available.",
    };
    // Neither is retryable: the backend says a retry of this job changes
    // nothing (candidate_pipeline.py _evidence_not_found, _registry_pool_empty).
    /* PARTIAL COVERAGE IS NOT "NOTHING MATCHED" (N1). The engine raises this
       code both when every search came back empty and when other questions
       returned evidence but a required one did not (_evidence_not_found:
       "although other questions returned evidence"). The record carries no
       structured count (its message is English prose and is never parsed),
       so the sentence is the one true in both: not found for ALL of them. */
    if (reason === "evidence_not_found") return {
      key: "prog.failure.evidenceIncomplete",
      fallback: "Published evidence was not found for all of the evidence questions this case requires, so no plan was written. Retrying this generation would not change that; revise the case before generating again.",
    };
    // Nothing was sent: a source held a patient-label line nobody restated or
    // accepted withholding (candidate_pipeline.py, patient_label_ambiguity.py).
    // Retrying this job changes nothing; a new submission asks the doctor.
    if (reason === "source_preparation_unresolved") return {
      key: "prog.failure.sourcePreparationUnresolved",
      fallback: "A source contains a line that starts with a patient label and may contain the patient's name, and no decision was recorded for its exact text, so nothing was sent to the AI. Generate again from the case; you will be asked to confirm the line holds no identifier, or to generate without it.",
    };
    if (reason === "registry_pool_empty") return {
      key: "prog.failure.registryPoolEmpty",
      fallback: "The exercise library has no exercise that matches this case yet, so no plan was written. Retrying will not change that until exercises are added; tell the clinic administrator.",
    };
    return (reason && TECHNICAL_CANDIDATE_KINDS.has(reason) && CANDIDATE_HOLD_REASONS[reason]) || {
      key: "prog.failure.serviceFailure",
      fallback: "A verified plan is not available for review.",
    };
  }
  if (family(code) === "CANDIDATE_HELD") {
    const reason = stopReason(code);
    return (reason && CANDIDATE_HOLD_REASONS[reason]) || CANDIDATE_HOLD_REASONS.hold;
  }
  return planFailureCopy(code, retryable);
}

/**
 * The three-layer pipeline's reason for a hold that landed in
 * `needs_clinician_input`. That state carries NO error code
 * (`mark_needs_clinician_input` clears it); the pipeline's failure kind
 * travels as the first escalation reason instead
 * (candidate_runner.clinical_context_assessment: `[{code: outcome.failure}]`).
 * Production job cedd73ec (2026-09-05) reached the doctor as "The record does
 * not name a reason for this stop" with `claim_unverified` sitting in that
 * field.
 */
export function heldReasonFromEscalation(job: OutcomeRecord): PlanFailureCopy | null {
  for (const entry of job.escalation_reasons ?? []) {
    const code =
      typeof entry === "string" ? entry : String((entry as Record<string, unknown>)?.code ?? "");
    const reason = code.trim().toLowerCase();
    if (reason && CANDIDATE_HOLD_REASONS[reason]) return CANDIDATE_HOLD_REASONS[reason];
  }
  return null;
}


/**
 * Which of the four this settled job is, or null while it is still running.
 */
export function resolveOutcome(job: OutcomeRecord | null | undefined): ProgressionOutcome | null {
  const status = (job?.status || "").trim();
  if (!job || !status) return null;

  const build = (id: ProgressionOutcomeId, unclassified = false): ProgressionOutcome => ({
    id,
    tone: id === "plan_ready" ? "ready" : id === "technical_failure" ? "danger" : "held",
    name: NAME[id],
    body: unclassified ? BODY_UNCLASSIFIED : status === "cancelled" ? BODY_CANCELLED : BODY[id],
    reason:
      stopReasonCopy(status, job.error_code, job.retryable)
      ?? (status === "needs_clinician_input" ? heldReasonFromEscalation(job) : null)
      ?? ((job.error_code?.trim() || job.error_message?.trim()) ? {
        key: "prog.failure.recordedReason",
        fallback: "The reason cannot be displayed here. Contact your clinic administrator before starting again.",
      } : null),
    code: (job.error_code || "").trim() || null,
    unclassified,
  });

  // Durable transport success can contain a stopped clinical artifact.
  /* THE TYPED OUTCOME, NOT THE STATUS. A saved technical-stop draft is
     `succeeded` (the draft the doctor completes) but no plan was generated: it
     stays a technical failure (never "Plan ready"), and it is NAMED as the
     saved draft it is, so the doctor knows there is a draft to complete
     (staging job 05d9d0e9). */
  if (job.outcome === "stopped_technical") {
    const failure = build("technical_failure");
    return ["succeeded", "approving", "approved", "rejected"].includes(status)
      ? { ...failure, name: DRAFT_TECHNICAL_STOP_NAME, body: DRAFT_TECHNICAL_STOP_BODY }
      : failure;
  }
  if (["succeeded", "approving", "approved", "rejected"].includes(status)) {
    /* THE PERSISTED OUTCOME DECIDES (S2): only completed_four_language is a
       plan ready; a draft_incomplete or a settled row without an outcome is a
       saved draft to complete, whatever the status says. */
    if (job.outcome !== "completed_four_language") return build("plan_incomplete");
    /* The outcome is the run's; a later edit makes a new master, and an older
       master's completion does not make the presented revision complete. */
    if (job.generation_completion != null && !hasCompleteGeneration(job.generation_completion, job.result)) {
      return build("plan_incomplete");
    }
    /* A plan exists, so the next screen is the plan. Escalation is not a
       reason to stop the doctor here: the review column states each reason
       and the decision cannot be taken until they are answered. */
    return build("plan_ready");
  }
  // The server stopped and named a clinician as the only way forward: the run
  // produced a context assessment instead of a plan, and the record carries it.
  if (status === "needs_clinician_input") return build("clinical_review_required");
  // A cancel is the clinic's own act, not a safety hold: it keeps the held
  // panel's shape but is NAMED as cancelled everywhere (progress screen,
  // history list), and its action re-opens the record rather than offering
  // to "resolve a clinical hold" that does not exist (staging patient 2's
  // history, 2026-09-06).
  if (status === "cancelled") return { ...build("generation_held"), cancelled: true, name: { key: "prog.state.cancelledName", fallback: "Generation cancelled" } };
  if (status !== "failed") return null;
  // C3: the server states the outcome kind. A clinical kind on a failed job is
  // a hold, whatever its code. A technical kind is the system failing to
  // finish only when the class says so (transient, validation): the server
  // also calls a `data` stop technical, because no retry can help one, and a
  // data stop is a policy block or a record precondition (CANDIDATE_HELD:<policy>,
  // PATIENT_NOT_FOUND; generation_episode._CODE_TO_CLASS).
  // It reads as the block it is, never as "nothing about the patient", and
  // offers no retry (ruling on P3-T4, 2026-09-13). Our own fault families are
  // read before that, on every record. The families and failure_class after
  // the technical block read records written before the contract, and a
  // technical record the class does not classify.
  const kind = (job.outcome_kind || "").trim();
  if (kind === "clinical") return build("generation_held");
  // Our own faults stay technical whatever class the record carries: a tenancy
  // violation is `data` on the backend, but it is an isolation fault, not a
  // block the doctor can act on.
  const at = family(job.error_code);
  if (TECHNICAL_FAMILIES.has(at)) return build("technical_failure");
  if (at === "CANDIDATE_HELD" && TECHNICAL_CANDIDATE_KINDS.has(stopReason(job.error_code) ?? "")) {
    return build("technical_failure");
  }
  if (kind === "technical") {
    const reported = planFailureClass(job.failure_class, job.error_code);
    if (reported === "data") return build("generation_held");
    if (reported === "transient" || reported === "validation") return build("technical_failure");
  }

  if (HELD_FAMILIES.has(at)) return build("generation_held");

  const failureClass = planFailureClass(job.failure_class, job.error_code);
  if (failureClass === "clinical") return build("generation_held");
  if (failureClass === "data") return build("generation_held");
  // `transient` and `validation` are both the system failing to finish: a
  // provider outage, a deadline, a draft that failed a check.
  if (failureClass) return build("technical_failure");
  // NOTHING CLASSIFIES THIS STOP. The four-state contract forces a name, and
  // "no plan came out and the record does not say why" is the technical side
  // of the line — but it is reported as unclassified so the screen withholds
  // the remedy line rather than asserting a diagnosis nobody has made.
  return build("technical_failure", true);
}

/* ──────────────────────────────────────────────────────────────────────────
   WHAT THE RECORD ACTUALLY CARRIES FOR A HELD RUN
   ────────────────────────────────────────────────────────────────────────── */

export type EvidenceGroup = {
  /** Heading key for this group of the server's own statements. */
  labelKey: string;
  labelDefault: string;
  items: string[];
};

export type HeldEvidence = {
  /** Where it came from, so the screen can say so rather than imply it. */
  source: "clinical_context_assessment" | "clinical_hold" | "none";
  groups: EvidenceGroup[];
  /** Escalation reason codes the record carries with the assessment. */
  reasonCodes: string[];
  /** C4: the reasons a clinical hold carries, each with its corpus key. */
  holdReasons: Array<{ code: string; messageKey: string; detail: string }>;
};

function strings(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value
    .map((entry) => (typeof entry === "string" ? entry.trim() : ""))
    .filter((entry) => entry.length > 0);
}

/**
 * The interpreter's own risks, as `risk — rationale`.
 *
 * `InterpretedRisk` is `{risk, rationale, evidence_query_ids}`
 * (clinical_safety_interpreter.py:201). The query ids are declared
 * machine-facing PubMed concepts and are deliberately not painted; the risk
 * and its rationale are the clinician-facing halves and are rendered verbatim.
 */
function risks(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  const out: string[] = [];
  for (const entry of value) {
    if (!entry || typeof entry !== "object") continue;
    const row = entry as Record<string, unknown>;
    const risk = typeof row.risk === "string" ? row.risk.trim() : "";
    const rationale = typeof row.rationale === "string" ? row.rationale.trim() : "";
    if (!risk && !rationale) continue;
    out.push(risk && rationale ? `${risk} — ${rationale}` : risk || rationale);
  }
  return out;
}

/**
 * The clinical detail a held run leaves on the record, rendered as the server
 * wrote it.
 *
 * ONE path carries clinical content, and it is worth being exact about which.
 * `mark_needs_clinician_input` writes the whole
 * `ClinicalSafetyInterpretation` dump into `result_json`, and GET
 * /plans/jobs/{id} returns it as `result` — so a run held for clinician input
 * arrives with its conflicts, its requested values, its risks and its
 * boundaries, in the clinician's own language.
 *
 * `mark_failed` writes NO result: a run held on a safety block leaves an error
 * code, a message and the stage it stopped in, and its interpretation goes to
 * `failure_trace_json`, which is operator-only and is not in
 * `JobStatusResponse` at all. So for those holds this returns `source: "none"`
 * and the screen says the record carries no further detail — which is true —
 * instead of implying an absence of danger.
 *
 * UNPROVEN AGAINST A REAL RECORD, AND IT IS THE BRANCH THAT PAINTS CLINICAL
 * CONTENT. No `needs_clinician_input` row exists on this stack: measured
 * 2026-09-04 the local database holds 62 jobs — 37 failed, 17 approved, 8
 * succeeded — and none of them is one. Every claim that
 * `mark_needs_clinician_input`'s `ClinicalSafetyInterpretation` dump renders
 * verbatim here is therefore proven against a payload the specs supply, exactly
 * like the PLAN READY gap, and it carries the same evidential status. That
 * matters more here than there, because this is the group that prints the
 * conflicts, risks and contraindications a doctor reads; the shape is taken
 * from `use_case.py` and `clinical_safety_interpreter.py` and has not yet been
 * checked against a row the system produced.
 */
export function heldEvidence(job: OutcomeRecord | null | undefined): HeldEvidence {
  const result = job?.result;
  const reasonCodes = (job?.escalation_reasons ?? [])
    .map((entry) =>
      typeof entry === "string" ? entry : String((entry as Record<string, unknown>)?.code ?? ""),
    )
    .map((code) => code.trim())
    .filter((code) => code.length > 0);

  /* C4: `result.hold = {kind: "clinical", reasons: [{code, message_key, detail}]}`.
     The server MERGES it into the stored assessment (routes.py get_plan_job,
     candidate_runner.c4_hold), so a real held record carries the hold's
     reasons AND the assessment below; neither replaces the other. */
  const hold = result && typeof result === "object" ? (result as { hold?: unknown }).hold : null;
  const rows =
    hold && typeof hold === "object" && (hold as { kind?: unknown }).kind === "clinical"
      ? (hold as { reasons?: unknown }).reasons
      : null;
  const holdReasons = (Array.isArray(rows) ? rows : [])
    .filter((row): row is Record<string, unknown> => !!row && typeof row === "object")
    .map((row) => ({
      code: String(row.code ?? ""),
      messageKey: String(row.message_key ?? ""),
      detail: typeof row.detail === "string" ? row.detail.trim() : "",
    }))
    .filter((row) => row.code || row.messageKey || row.detail);
  const bare: HeldEvidence["source"] = holdReasons.length ? "clinical_hold" : "none";

  if (!result || typeof result !== "object") {
    return { source: bare, groups: [], reasonCodes, holdReasons };
  }
  if (result.artifact_type !== "clinical_context_assessment") {
    return { source: bare, groups: [], reasonCodes, holdReasons };
  }

  const groups: EvidenceGroup[] = [
    {
      labelKey: "prog.evidence.requiredInputs",
      labelDefault: "Values the assessment asked for",
      items: strings(result.required_clinician_inputs),
    },
    {
      labelKey: "prog.evidence.conflicts",
      labelDefault: "Contradictions found in the record",
      items: strings(result.clinical_data_conflicts),
    },
    {
      labelKey: "prog.evidence.risks",
      labelDefault: "Risks the assessment identified",
      items: risks(result.risks),
    },
    {
      labelKey: "prog.evidence.contraindications",
      labelDefault: "Contraindications the assessment identified",
      items: strings(result.contraindications),
    },
    {
      labelKey: "prog.evidence.uncertainty",
      labelDefault: "What the case leaves uncertain",
      items: strings(result.uncertainty),
    },
    {
      labelKey: "prog.evidence.monitoring",
      labelDefault: "Monitoring boundaries stated",
      items: strings(result.monitoring_boundaries),
    },
    {
      labelKey: "prog.evidence.progression",
      labelDefault: "Progression boundaries stated",
      items: strings(result.progression_boundaries),
    },
  ].filter((group) => group.items.length > 0);

  return {
    source: groups.length ? "clinical_context_assessment" : bare,
    groups,
    reasonCodes,
    holdReasons,
  };
}

/**
 * The reason a held-for-input run gives, from its own escalation code.
 *
 * `ClinicalContextNeedsInput` carries `escalation_reasons: [{code}]` where the
 * code is the interpreter's block reason (use_case.py:558). Those reasons are
 * already written in four languages under the safety-interpretation family, so
 * they are resolved through it rather than translated a second time.
 */
export function escalationReasonCopy(code: string): PlanFailureCopy | null {
  const trimmed = code.trim();
  if (!trimmed) return null;
  return planFailureCopy(`SAFETY_INTERPRETATION_BLOCKED:${trimmed}`);
}
