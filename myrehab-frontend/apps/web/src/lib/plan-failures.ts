/**
 * Why a generation did not produce a plan, in the doctor's language.
 *
 * The backend answers a refused or failed generation with `{code, message}`.
 * The message is written for a log; the code is the stable fact. This maps the
 * code to a sentence a clinician can act on.
 *
 * It lives here because two screens need the same answer and were giving
 * different ones: the composer translated the code when a request was refused,
 * while the review screen — the one a doctor opens later, from the queue, when
 * they have forgotten what they submitted — said only "The plan result is
 * unavailable, so approval is withheld." A job that failed on a plan quota and
 * a job that failed on a safety block read identically there.
 */

export type PlanFailureCopy = {
  key: string;
  fallback: string;
  /* This sentence already settles the retry question, so the class-level
     instruction beside it would be the same advice twice on one screen. Marked
     on the entry rather than sniffed from the text: a translated corpus makes
     any string test meaningless in three of the four languages. */
  remedy?: true;
  /* THIS SENTENCE INVITES A RETRY ("Please try again", "press Retry"). The
     record carries the retry verdict (`retryable`, plan_generation_jobs); a
     sentence that says the opposite of the record is replaced by
     NOT_RETRYABLE when the record says false (staging jobs 270c0634 and
     f9416806, 2026-10-17: PROVIDER_REQUEST_INVALID with retryable:false read
     "Попробуйте ещё раз"). Marked on the entry, like `remedy`, never sniffed
     from translated text. */
  invitesRetry?: true;
};

/** The sentence for a failure the record marks `retryable: false` whose code's own sentence would invite a retry. */
const NOT_RETRYABLE: PlanFailureCopy = {
  key: 'composerRefusedNotRetryable',
  fallback: 'The plan could not be written. This attempt cannot be resumed; contact your clinic administrator before starting again.',
  remedy: true,
};

const BY_CODE: Readonly<Record<string, PlanFailureCopy>> = {
  VERIFICATION_CAPACITY_EXCEEDED: {
    key: 'prog.failure.verificationCapacity',
    fallback: 'Full verification could not fit this request. No complete plan was verified. Repeating the unchanged request does not resolve this capacity limit; contact your clinic administrator.',
    remedy: true,
  },
  GENERATION_DEADLINE_EXPIRED: {
    key: 'prog.failure.submissionDeadline',
    fallback: 'Plan preparation exceeded the time limit measured from submission. No plan was approved or published. This job cannot resume; contact your clinic administrator before starting again.',
    remedy: true,
  },
  GENERATION_SPEND_CAP_REACHED: {
    key: 'prog.failure.processingLimit',
    fallback: "No verified plan is available. This attempt cannot be resumed. Contact your clinic administrator before starting again.",
  },
  PHYSICAL_CALL_CAP_REACHED: {
    key: 'prog.failure.processingLimit',
    fallback: "No verified plan is available. This attempt cannot be resumed. Contact your clinic administrator before starting again.",
  },
  PLAN_LIMIT_EXCEEDED: {
    key: 'composerRefusedLimit',
    fallback: 'This patient has reached the number of plans allowed.',
  },
  GENERATION_COOLDOWN: {
    key: 'composerRefusedCooldown',
    fallback: "Plan preparation was started recently for this patient. Please wait before starting again.",
    remedy: true,
  },
  SAFETY_BLOCKED: {
    key: 'composerRefusedSafety',
    fallback: 'A safety check stopped this plan before it was written.',
  },
  SAFETY_INTERPRETATION_BLOCKED: {
    key: 'composerRefusedSafety',
    fallback: 'A safety check stopped this plan before it was written.',
  },
  PATIENT_NOT_FOUND: {
    key: 'composerRefusedPatient',
    fallback: 'That patient is no longer on your list.',
  },
  TENANCY_VIOLATION: {
    key: 'composerRefusedClinic',
    fallback: 'That patient belongs to another clinic.',
  },
  SCHEMA_VALIDATION_FAILED: {
    key: 'composerRefusedWrite',
    fallback: 'The plan could not be written just now. Please try again.',
    invitesRetry: true,
  },
  LANGUAGE_MISMATCH: {
    key: 'composerRefusedWrite',
    fallback: 'The plan could not be written just now. Please try again.',
    invitesRetry: true,
  },
  LLM_UPSTREAM_ERROR: {
    key: 'composerRefusedWrite',
    fallback: 'The plan could not be written just now. Please try again.',
    remedy: true,
    invitesRetry: true,
  },
  // v1.1 taxonomy (2026-09-01): the backend now reports provider failures as
  // precise codes. The three transient ones share the retry copy; an account
  // failure is an administrator problem and retrying will not help, so it
  // gets its own message.
  PROVIDER_RATE_LIMIT: {
    key: 'composerRefusedWrite',
    fallback: 'The plan could not be written just now. Please try again.',
    remedy: true,
    invitesRetry: true,
  },
  PROVIDER_TIMEOUT: {
    key: 'composerRefusedWrite',
    fallback: 'The plan could not be written just now. Please try again.',
    remedy: true,
    invitesRetry: true,
  },
  PROVIDER_UNAVAILABLE: {
    key: 'composerProviderUnavailable',
    fallback: 'The generation service connection was interrupted. No verified plan is available.',
  },
  PROVIDER_5XX: {
    key: 'composerRefusedWrite',
    fallback: 'The plan could not be written just now. Please try again.',
    remedy: true,
    invitesRetry: true,
  },
  PROVIDER_REQUEST_INVALID: {
    key: 'composerRefusedWrite',
    fallback: 'The plan could not be written just now. Please try again.',
    invitesRetry: true,
  },
  PROVIDER_AUTH_FAILURE: {
    key: 'composerRefusedProviderAccount',
    fallback:
      "Plan preparation is unavailable. Contact your clinic administrator.",
    remedy: true,
  },
  /* Owner contract 2026-10-10: a cause waiting cannot cure stops at once; the
     doctor is told the AI service is unavailable, the case is kept, and Retry
     re-submits it once the operator has fixed the cause (alert raised server-side). */
  PROVIDER_QUOTA_EXHAUSTED: {
    key: 'composerRefusedAiUnavailable',
    fallback: 'AI service unavailable. Your case is saved — press Retry.',
    invitesRetry: true,
  },
  SOURCE_PERMISSION_REQUIRED: {
    key: 'composerRefusedAiUnavailable',
    fallback: 'AI service unavailable. Your case is saved — press Retry.',
    invitesRetry: true,
  },
  EVIDENCE_UNAVAILABLE: {
    key: 'composerRefusedEvidence',
    fallback: 'The evidence sources could not be reached, so no plan was written.',
  },
  /* THE TWO MOST COMMON INTERRUPTIONS, AND THE ONES THAT HAD NO WORDS.
     `STALE_ABANDONED` (job_repo.py) is written when a claimed job stops
     heartbeating and the reaper terminal-fails it; `PROCESS_RESTART`
     (jobs/recovery.py) when the worker process goes away mid-generation. Both
     store an error_code and leave failure_class NULL, so they arrived here
     unclassified: named as an unexplained stop, with the transient "generating
     again is likely to succeed" line withheld -- from the one failure whose own
     stored message already says "please retry". Deliberately no `remedy` flag:
     this sentence gives the CAUSE and the class action beside it gives the
     retry verdict, so neither repeats the other. */
  STALE_ABANDONED: {
    key: 'composerRefusedInterrupted',
    fallback:
      "Plan preparation was interrupted before completion.",
  },
  PROCESS_RESTART: {
    key: 'composerRefusedInterrupted',
    fallback:
      "Plan preparation was interrupted before completion.",
  },
  /* THE FOUR CODES THAT HAD NO WORDS AT ALL.
     Each fell through planFailureCopy to `planFailedUnexplained` — the generic
     "stopped before a plan was written" line — so four distinct, reachable
     failures with four different remedies read identically, and read as
     nothing having happened. All four are raised on the worker path AFTER the
     job row exists, so the record is there in every case.

     They are deliberately NOT merged. v1.1 section 13 separates LLM_TRUNCATED
     from TOOL_CALL_MISSING precisely because the remedies are opposite, and
     the worker's own classifier (jobs/worker.py) splits them on the same
     grounds; collapsing them in the copy would undo that at the last step. */
  // worker.py: the watchdog fired at PLAN_V2_OUTCOME_TIMEOUT_SECONDS. Real work
  // was done and billed; no plan came out of it. `remedy` because the class
  // line ("generating again is likely to succeed") is over-confident here — a
  // case long enough to time out once can do it again, and saying so is honest.
  JOB_TIMEOUT: {
    key: 'composerRefusedTimeout',
    fallback:
      "Preparing the plan took too long and stopped before completion. No verified plan is available.",
    remedy: true,
  },
  // The provider skipped the tool call and returned no structured plan
  // (domain/errors.py). No `remedy`: the class line is right, and the worker's
  // own message says a retry is reasonable.
  TOOL_CALL_MISSING: {
    key: 'composerRefusedNoStructuredResult',
    fallback:
      "Part of the plan could not be completed. No verified plan is available.",
  },
  // The opposite failure, and the opposite remedy: the model ran out of output
  // budget mid-answer, so an identical retry fails identically.
  LLM_TRUNCATED: {
    key: 'composerRefusedTruncated',
    fallback:
      "The plan was incomplete and could not be verified. Contact your clinic administrator before starting again.",
    remedy: true,
  },
  // A per-call deadline expired on a right-sized route (2026-09-03, G1). The
  // service no longer retries the identical call or hands it to a slower
  // model, because production proved both only re-bill the same failure. The
  // remedy is the same as truncation: a smaller case, or reconciliation.
  // Measured BEFORE the call (2026-09-03, G2): the request did not fit the
  // model's input window with headroom, so nothing was sent and nothing was
  // billed or cut. The remedy is structural (split or reconcile), never "try
  // again": the same case measures the same size every time.
  CONTEXT_OVERFLOW: {
    key: 'composerRefusedContextOverflow',
    fallback:
      "This case history could not be processed in full. No plan was prepared. Contact your clinic administrator; do not remove clinically important details.",
    remedy: true,
  },
  LLM_TIMEOUT: {
    key: 'composerRefusedWorkSizeTimeout',
    fallback:
      "Preparing the plan took too long and stopped before completion. No verified plan is available.",
    remedy: true,
  },
  /* A SAFETY REFUSAL THAT WORKED, NOT A CRASH.
     use_case.py raises this two ways: NCBI unreachable, so a citation cannot be
     confirmed; or a plan item that claimed evidence has no PMID that resolves.
     Either way the rule is the same — never save a plan citing evidence that is
     not verifiably real. The state name for its class is "Stopped by a check"
     and the tone is the held/caution rail, so the refusal reads as a decision
     rather than a fault without the sentence having to say so twice. */
  /* A FAIL-CLOSED EVIDENCE REFUSAL — now only that.
     This used to say "either the source was unreachable or a citation did not
     resolve", because one code carried both. The outage half is now
     EVIDENCE_SOURCE_UNREACHABLE, so naming it here would describe a case that
     no longer routes to this sentence. `remedy` for the same reason
     CLAIM_EVIDENCE_BLOCKED has it: this is its formal twin, and the clinical
     class line ("correct the case in the patient record") is too specific —
     what failed is a citation in the draft, not a fact in the record. */
  EVIDENCE_VERIFICATION_FAILED: {
    key: 'composerRefusedEvidenceUnverified',
    fallback:
      "A citation supporting this plan could not be verified. No verified plan is available.",
    remedy: true,
  },
  /* THE OUTAGE HALF. Not a refusal, and it must not read like one: nothing is
     wrong with the plan or the case, and the identical request succeeds once
     the service returns. Deliberately a separate sentence rather than a
     reuse of composerRefusedEvidence, which covers retrieval DURING
     generation and offers no retry verdict. */
  EVIDENCE_SOURCE_UNREACHABLE: {
    key: 'composerRefusedEvidenceSourceDown',
    fallback:
      "Published evidence could not be reached, so the plan could not be verified.",
    remedy: true,
  },
  /* The plan was BUILT and then refused at the audit gate: the tamper-evident
     ledger row could not be written, and a plan the system cannot account for
     is never offered (jobs/worker.py). The backend assigns this code no
     failure_class, so it renders on the neutral "Not generated" pill and gets
     no class action line — the sentence has to carry the whole meaning. */
  EVIDENCE_LEDGER_WRITE_FAILED: {
    key: 'composerRefusedLedger',
    fallback:
      "The plan could not be saved with its required review history. Contact your clinic administrator.",
  },
};

// Codes the backend emits at TOP LEVEL, not under a safety-interpretation
// prefix. They previously lived only in SAFETY_INTERPRETATION_REASONS, where
// the resolver could never reach them, so their carefully written clinician
// sentences were unreachable dead weight in all four locales.
const TOP_LEVEL_CLINICAL: Readonly<Record<string, PlanFailureCopy>> = {
  // The wrong-side never-event. Its four-language copy has existed all along
  // and was reachable ONLY under a `SAFETY_INTERPRETATION_BLOCKED:` prefix,
  // while the backend raises it as a bare top-level code (domain/errors.py).
  // So the one failure a doctor most needs named rendered as the generic
  // "stopped before a plan was written", beside a retry affordance -- and
  // retrying a laterality contradiction is exactly the wrong action.
  LATERALITY_MISMATCH: {
    key: 'composerRefusedLaterality',
    fallback:
      'The case describes one side and the record describes the other, so no '
      + 'plan was written. This needs to be resolved in the record before '
      + 'generating again.',
    remedy: true,
  },
  CLAIM_EVIDENCE_BLOCKED: {
    key: 'composerRefusedClaimEvidence',
    fallback:
      'Some of the clinical statements in this plan could not be grounded in the '
      + 'retrieved evidence, so no plan was written. Reviewing the case detail or '
      + 'the available evidence is more likely to help than generating again.',
    remedy: true,
  },
  EXERCISE_REGISTRY_UNAVAILABLE: {
    key: 'composerRefusedRegistryUnavailable',
    fallback:
      "The exercise library is unavailable, so exercises could not be selected.",
    remedy: true,
  },
};

const SAFETY_INTERPRETATION_REASONS: Readonly<Record<string, PlanFailureCopy>> = {
  IMMEDIATE_CLINICAL_REVIEW_REQUIRED: {
    key: 'composerRefusedSafetyImmediateReview',
    fallback:
      'This case requires immediate clinical review before rehabilitation planning can continue.',
  },
  CLINICAL_INTERPRETATION_INSUFFICIENT: {
    key: 'composerRefusedSafetyInsufficient',
    fallback:
      'The case history does not contain enough information for safe rehabilitation planning.',
  },
  REQUIRED_SAFETY_EVIDENCE_UNAVAILABLE: {
    key: 'composerRefusedEvidence',
    fallback: 'The evidence sources could not be reached, so no plan was written.',
  },
  /* CLINICAL stops. These were unmapped, so they fell through to the generic
     "This generation stopped before a plan was written. Nothing was saved." —
     which reads as a crash and invites a retry. A laterality contradiction is a
     wrong-side never-event: the correct action is to correct the record, not to
     press the button again. */
  LATERALITY_MISMATCH: {
    key: 'composerRefusedLaterality',
    fallback:
      'The case history states different sides for the same problem. Correct the affected side in the record before generating — retrying will not resolve it.',
    remedy: true,
  },
  CLAIM_EVIDENCE_BLOCKED: {
    key: 'composerRefusedClaimEvidence',
    fallback:
      'Part of the plan could not be supported by the retrieved evidence, so no plan was written rather than an unsupported one.',
  },
  EXERCISE_REGISTRY_UNAVAILABLE: {
    key: 'composerRefusedRegistry',
    fallback:
      "The exercise library is unavailable, so exercises could not be selected.",
  },
};

/**
 * The sentence for a code, or null when the code is one we have no wording for.
 *
 * Null on purpose rather than a guess: an unmapped code means the backend has
 * grown a failure this UI has never been told about, and inventing a
 * reassuring sentence for it would hide exactly the case worth seeing.
 */
export function planFailureCopy(code: string | null | undefined, retryable?: boolean | null): PlanFailureCopy | null {
  const copy = planFailureCopyByCode(code);
  /* The record's retry verdict wins over the code's sentence: a code whose
     sentence invites a retry is not retryable when the record says so. */
  return copy?.invitesRetry && retryable === false ? NOT_RETRYABLE : copy;
}

function planFailureCopyByCode(code: string | null | undefined): PlanFailureCopy | null {
  if (!code) return null;
  const normalized = code.trim().toUpperCase();
  const exact = BY_CODE[normalized] ?? TOP_LEVEL_CLINICAL[normalized];
  if (exact) return exact;

  // A QUALIFIED CODE MUST STILL FIND ITS FAMILY.
  //
  // This resolved a reason ONLY under `SAFETY_INTERPRETATION_BLOCKED:`. The
  // backend also emits qualified codes in other families -- most importantly
  // `CLAIM_EVIDENCE_BLOCKED:<reason>` (use_case.py) -- and those fell through
  // to `null`, so the doctor got the generic "stopped before a plan was
  // written" for a fail-closed EVIDENCE refusal, which is the strongest
  // clinical decision this system makes.
  //
  // Observed live 2026-09-02, job 4e6fd3cc (uz-Cyrl neurological, 678s):
  // `CLAIM_EVIDENCE_BLOCKED:preassembly_claim_graph_rejected` rendered as an
  // unexplained stop.
  //
  // Unknown FAMILIES still return null on purpose: inventing a reassuring
  // sentence for a failure this UI has never been told about would hide
  // exactly the case worth seeing.
  const [family, reason] = normalized.split(':', 2);
  if (family === 'SAFETY_INTERPRETATION_BLOCKED') {
    return SAFETY_INTERPRETATION_REASONS[reason] ?? BY_CODE.SAFETY_INTERPRETATION_BLOCKED;
  }
  if (family && (BY_CODE[family] || TOP_LEVEL_CLINICAL[family])) {
    return BY_CODE[family] ?? TOP_LEVEL_CLINICAL[family];
  }
  return null;
}

/** Every code this UI can put into words — used by the coverage check. */
export const KNOWN_FAILURE_CODES: readonly string[] = [
  ...Object.keys(BY_CODE),
  ...Object.keys(TOP_LEVEL_CLINICAL),
];

/* ──────────────────────────────────────────────────────────────────────────
   WHICH KIND OF STOP THIS WAS — a clinical hold is not a crash.
   ────────────────────────────────────────────────────────────────────────── */

/**
 * The four classes the backend assigns to a failed generation.
 *
 * Source of truth: `plan_generation_jobs.failure_class`, computed by
 * `app/services/generation_episode.py::class_for_code` and returned by
 * GET /plans/jobs/{id} as `failure_class` (plan_generation/api/schemas.py).
 */
export type PlanFailureClass = 'transient' | 'validation' | 'clinical' | 'data';

const FAILURE_CLASSES: ReadonlySet<string> = new Set([
  'transient',
  'validation',
  'clinical',
  'data',
]);

/**
 * Mirror of `_CODE_TO_CLASS` in app/services/generation_episode.py.
 *
 * It exists because only ONE of the two endpoints carries the class.
 * GET /plans/jobs/{id} returns `failure_class`; GET /plans/jobs — the list the
 * composer's recent-work rail is built from — does not: `JobListItemDTO`
 * carries `error_code` and `error_message` and no class. Without this the
 * composer would still render a wrong-side never-event and a provider crash
 * identically, in the same rail as the Generate button.
 *
 * The server's own value always wins where it exists; this answers only where
 * the API was never asked. An unknown code stays unknown for the same reason
 * it does on the server: a guessed class puts a confident word on something
 * nobody has diagnosed.
 */
const CLASS_BY_CODE: Readonly<Record<string, PlanFailureClass>> = {
  VERIFICATION_CAPACITY_EXCEEDED: 'validation',
  GENERATION_DEADLINE_EXPIRED: 'validation',
  GENERATION_SPEND_CAP_REACHED: 'validation',
  LLM_UPSTREAM_ERROR: 'transient',
  PROVIDER_RATE_LIMIT: 'transient',
  PROVIDER_TIMEOUT: 'transient',
  PROVIDER_UNAVAILABLE: 'transient',
  PROVIDER_5XX: 'transient',
  PROVIDER_AUTH_FAILURE: 'transient',
  PROVIDER_QUOTA_EXHAUSTED: 'transient',
  SOURCE_PERMISSION_REQUIRED: 'transient',
  JOB_TIMEOUT: 'transient',
  TOOL_CALL_MISSING: 'transient',
  // Interruptions. Nothing about the request was wrong; the run lost its worker.
  STALE_ABANDONED: 'transient',
  PROCESS_RESTART: 'transient',
  // Our infrastructure, not a finding about the patient: the same request
  // succeeds once the registry returns.
  // The literature service being down is an outage, not a claim that failed.
  EVIDENCE_SOURCE_UNREACHABLE: 'transient',
  EXERCISE_REGISTRY_UNAVAILABLE: 'transient',
  LLM_TRUNCATED: 'validation',
  LLM_TIMEOUT: 'validation',
  CONTEXT_OVERFLOW: 'validation',
  SCHEMA_VALIDATION_FAILED: 'validation',
  PROVIDER_REQUEST_INVALID: 'validation',
  LANGUAGE_MISMATCH: 'validation',
  /* Was 'validation' here, mirroring a backend value that has since moved.
     What still reaches this code is the half that cannot be retried away: a
     grounded claim with no PMID that resolves. That is the same decision as
     CLAIM_EVIDENCE_BLOCKED, and the two now agree. */
  EVIDENCE_VERIFICATION_FAILED: 'clinical',
  PLAN_LIMIT_EXCEEDED: 'validation',
  SAFETY_BLOCKED: 'clinical',
  SAFETY_INTERPRETATION_BLOCKED: 'clinical',
  // The wrong-side never-event, and the fail-closed evidence refusal.
  LATERALITY_MISMATCH: 'clinical',
  CLAIM_EVIDENCE_BLOCKED: 'clinical',
  PATIENT_NOT_FOUND: 'data',
  TENANCY_VIOLATION: 'data',
};

/** The class the server reported, or the one this code is known to belong to. */
export function planFailureClass(
  reported: string | null | undefined,
  code: string | null | undefined,
): PlanFailureClass | null {
  if (reported && FAILURE_CLASSES.has(reported)) return reported as PlanFailureClass;
  if (!code) return null;
  const normalized = code.trim().toUpperCase();
  const exact = CLASS_BY_CODE[normalized];
  if (exact) return exact;
  // A qualified code keeps its family's class, exactly as `class_for_code`
  // does with `str.partition(':')`. An unknown family stays null.
  const [family, reason] = normalized.split(':', 2);
  return reason === undefined ? null : (CLASS_BY_CODE[family] ?? null);
}

export type PlanStopState = {
  /** null when no class is known for this code — reported as unknown, not guessed. */
  failureClass: PlanFailureClass | null;
  /** 'danger' — our system broke. 'caution' — the run was HELD, not crashed. */
  tone: 'caution' | 'danger';
  /** Name the state before describing it (canonical spec section 19). */
  name: PlanFailureCopy;
  /** What to do next. Null for an unknown class: no instruction beats a guess. */
  action: PlanFailureCopy | null;
};
/* There was a `retryWorthwhile: boolean` here. It was read by nothing, and no
   single value for it was true of the `validation` class: LLM_TRUNCATED fails
   an identical retry identically (the backend says so where it classifies it),
   while SCHEMA_VALIDATION_FAILED is a check on a NON-DETERMINISTIC draft that
   the same request may well pass next time. A field that is unread and cannot
   be given a defensible value is a claim waiting to be believed. `failureClass`
   is what a caller should branch on. */

const CLINICAL_NAME: PlanFailureCopy = {
  key: 'composer.gen.clinicalReviewRequired',
  fallback: 'Stopped before a plan was written',
};
const TECHNICAL_NAME: PlanFailureCopy = {
  key: 'composer.gen.technicalFailure',
  fallback: "Plan not completed",
};

/**
 * How a settled, unfinished generation must be presented.
 *
 * One resolver for all three screens that render this — the progress overlay,
 * the review screen the overlay hands over to, and the composer's recent-work
 * rail — because they were each deciding it separately and only one of them
 * decided it at all.
 *
 * The distinction is clinical, not cosmetic. A `clinical` stop is a refusal on
 * the case: LATERALITY_MISMATCH is a wrong-side never-event and
 * CLAIM_EVIDENCE_BLOCKED is a fail-closed evidence refusal. Generating again
 * with the case unchanged asks the same question and stops the same way, so
 * the state must not read as a crash and must not invite a retry. A `data`
 * stop is about the record (consent, roster, clinic), and TENANCY_VIOLATION is
 * a fault in OUR isolation — presenting either under "Clinical review
 * required" would assert something untrue about the patient.
 */
export function planStopState(
  reported: string | null | undefined,
  code: string | null | undefined,
): PlanStopState {
  const failureClass = planFailureClass(reported, code);
  switch (failureClass) {
    case 'clinical':
      return {
        failureClass,
        tone: 'caution',
        name: CLINICAL_NAME,
        action: {
          key: 'composer.gen.actionClinical',
          fallback:
            "Review the clinical findings and update the patient record before continuing.",
        },
      };
    case 'validation':
      return {
        failureClass,
        tone: 'caution',
        /* "The request was not accepted" was wrong for half this class:
           SCHEMA_VALIDATION_FAILED and LANGUAGE_MISMATCH are checks on the
           DRAFT PLAN, not on the request. This names what is common to all of
           them without asserting which side failed. */
        name: { key: 'composer.gen.stoppedByCheck', fallback: 'Stopped by a check' },
        action: {
          key: 'composer.gen.actionValidation',
          /* NOT a retry verdict. It used to read "Generating again without
             changing the request will stop the same way", which contradicted
             the copy shown directly above it for three of the six codes in this
             class ("The plan could not be written just now. Please try again.")
             and was simply false for them: a schema or language check runs
             against a non-deterministic draft. What IS true of every code in
             this class is which side of the system is in question. */
          fallback:
            "Review the explanation below before continuing.",
        },
      };
    case 'data':
      return {
        failureClass,
        tone: 'caution',
        name: { key: 'composer.gen.recordNotReady', fallback: 'The patient record is not ready' },
        action: {
          key: 'composer.gen.actionData',
          fallback: 'Fix this on the patient record before generating a plan.',
        },
      };
    case 'transient':
      return {
        failureClass,
        tone: 'danger',
        name: TECHNICAL_NAME,
        action: {
          key: 'composer.gen.actionTransient',
          fallback:
            "You may try again when the option is available.",
        },
      };
    default:
      /* No class: a failure this UI has never been told about. It used to be
         named TECHNICAL_NAME, which is a diagnosis nobody has made — and the
         jobs landing here were exactly the ones that most deserved the weaker
         word (STALE_ABANDONED and PROCESS_RESTART sat here until they were
         classified). "Not generated" states the only thing that is known: no
         plan came out. No instruction either, for the same reason. */
      return {
        failureClass: null,
        tone: 'danger',
        name: { key: 'planStatusFailed', fallback: 'Not generated' },
        action: null,
      };
  }
}
