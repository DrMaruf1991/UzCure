from __future__ import annotations


class DomainError(Exception):
    """Base for domain-layer exceptions. Presentation layer maps these to HTTP."""

    code: str = "DOMAIN_ERROR"

    def __init__(self, message: str = "", *, code: str | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code


class GenerationDeadlineExpired(DomainError):
    """Admission expired before a durable job could be accepted."""
    code = "GENERATION_DEADLINE_EXPIRED"


class TenancyViolation(DomainError):
    code = "TENANCY_VIOLATION"


class PatientNotFound(DomainError):
    code = "PATIENT_NOT_FOUND"


class ClinicalDocumentUnavailable(DomainError):
    """The submitted source document has no authorized, durable text snapshot."""

    code = "CLINICAL_DOCUMENT_UNAVAILABLE"


class PlanLimitExceeded(DomainError):
    code = "PLAN_LIMIT_EXCEEDED"


class SafetyVerdictBlocked(DomainError):
    """Hard safety block — patient cannot receive an active rehab plan."""

    code = "SAFETY_BLOCKED"


class ClinicalContextNeedsInput(DomainError):
    """Generation paused before evidence/planning until context is reconciled."""

    code = "CLINICAL_CONTEXT_NEEDS_INPUT"

    def __init__(self, assessment: dict):
        super().__init__(
            "Clinical context requires clinician input before rehabilitation generation."
        )
        self.assessment = assessment


class LLMUpstreamError(DomainError):
    code = "LLM_UPSTREAM_ERROR"


class LLMPostprocessingError(DomainError):
    """A completed provider response could not be processed by local code.

    Repeating a paid request does not repair a local implementation fault.
    The adapter attaches the provider-reported usage before raising.
    """

    code = "LLM_POSTPROCESSING_ERROR"


class LLMTimeoutError(DomainError, TimeoutError):
    """One provider call ran past its per-call deadline.

    Raised typed, with the stage and the seconds spent, instead of being folded
    into LLMUpstreamError. Production 2026-09-01..02 (audit A-F6): every such
    timeout was failed over to two unfunded providers, reported as "No
    configured generation provider is currently available", classified
    transient, and re-run at full price with the same result. A timeout is a
    work-size fault: the same call cannot succeed by being retried at the same
    size or on a slower model, so it is not retryable and never failed over.

    Also a `TimeoutError`: it IS one, and inheriting says so, so every handler
    that already treats a timeout as a timeout keeps working when the typed
    error is raised at the provider boundary for every stage. `DomainError`
    comes first, so classifiers that ask "is this typed?" still answer yes.
    """

    code = "LLM_TIMEOUT"

    def __init__(self, message: str, *, stage: str = "", elapsed_s: float = 0.0):
        super().__init__(message)
        self.stage = stage
        self.elapsed_s = elapsed_s


class ContextOverflowError(DomainError):
    """A request was measured BEFORE sending and does not fit the model's input
    window with headroom (G2, INV-1). Typed and fail-closed: nothing was sent,
    nothing was billed, nothing was silently cut. Never retried at the same
    size, never failed over — a different provider does not shrink the case.
    Carries the measurement so the doctor-facing message and the ledger can
    name the numbers instead of a generic 'too large'."""

    code = "CONTEXT_OVERFLOW"

    def __init__(
        self,
        message: str,
        *,
        stage: str = "",
        input_tokens: int = 0,
        output_ceiling: int = 0,
        limit_tokens: int = 0,
    ):
        super().__init__(message)
        self.stage = stage
        self.input_tokens = input_tokens
        self.output_ceiling = output_ceiling
        self.limit_tokens = limit_tokens


class ToolCallMissingError(DomainError):
    """The LLM returned a response with no tool_use block for the required tool.

    This is the extended-thinking failure mode: when thinking is enabled the
    Anthropic API forbids forcing tool_choice (`tool`/`any` are rejected), so the
    provider must use `tool_choice: auto` — which lets the model answer in prose
    and skip the `submit_plan` tool entirely. That yields no structured plan.

    It is raised as a distinct error (not a generic upstream failure) so the use
    case can recover deterministically: retry once with thinking disabled and the
    tool forced (the former `LLMRequest.force_tool`, removed: no adapter read it), which the API permits and which
    guarantees the tool is called. Non-Anthropic providers already force the tool
    and never raise this.
    """

    code = "TOOL_CALL_MISSING"


class DegenerateOutputError(ToolCallMissingError):
    """The provider's streamed answer degenerated and the stream was aborted.

    Strict json_schema decoding still admits unlimited insignificant JSON
    whitespace, and the model can enter an endless whitespace loop inside an
    otherwise valid object (openai/openai-node#1185). Staging job f02805cf
    (2026-10-01): the author answer entered such a loop at char 1,693 and spent
    its whole 36,590-token ceiling and 156 s of the 180 s generation budget on
    whitespace before it failed LLM_TRUNCATED.

    Distinct from LLM_TRUNCATED ON PURPOSE. A truncation is an answer too large
    for its ceiling and an identical retry fails identically; this is a
    stochastic sampling fault of one response, so a technical re-issue of the
    same call can succeed. Detected on whitespace alone, never on content.

    A ToolCallMissingError subclass because that is what it is to every
    existing handler: no complete structured response was returned, no
    fallback provider is tried, and every `except ToolCallMissingError` keeps
    catching it. The adapter attaches the partial text as a diagnostic
    `response_artifact` and the known usage as `usage`.
    """

    code = "LLM_DEGENERATE_OUTPUT"

    def __init__(
        self,
        message: str,
        *,
        stage: str = "",
        elapsed_s: float = 0.0,
        whitespace_run: int = 0,
        output_chars: int = 0,
    ):
        super().__init__(message)
        self.stage = stage
        self.elapsed_s = elapsed_s
        self.whitespace_run = whitespace_run
        self.output_chars = output_chars


class EvidenceVerificationFailed(DomainError):
    """Retrieved-evidence PMID verification failed — fail-closed by policy (V4).

    Raised when a registry-miss plan was grounded in external evidence but that
    evidence cannot be confirmed real against live NCBI before save: either NCBI
    is unreachable (cannot confirm), or an exercise that claimed evidence is left
    with no PMID that resolves at NCBI. A plan must never save citing evidence
    that is not verifiably real, so generation fails rather than emit it."""

    code = "EVIDENCE_VERIFICATION_FAILED"


class EvidenceSourceUnreachable(EvidenceVerificationFailed):
    """NCBI could not be REACHED to confirm evidence -- not a claim that failed.

    Split out of `EvidenceVerificationFailed`, whose docstring above admits the
    conflation: "either NCBI is unreachable (cannot confirm), OR an exercise that
    claimed evidence is left with no PMID that resolves". Those are two failures
    with opposite remedies sharing one code, exactly like the LLM_TRUNCATED /
    TOOL_CALL_MISSING pair that was already split:

      * source unreachable  -> an outage. Nothing is wrong with the plan or the
        case; the same request later succeeds. TRANSIENT.
      * no verifying PMID   -> a grounded claim that cannot be substantiated.
        Retrying changes nothing. CLINICAL, like CLAIM_EVIDENCE_BLOCKED.

    Both still fail closed -- a plan never saves citing unverifiable evidence --
    so this changes what the doctor is TOLD, never what is delivered.

    Deliberately a SUBCLASS: every existing `except EvidenceVerificationFailed`
    still catches it, so no fail-closed handler is weakened by the split.
    """

    code = "EVIDENCE_SOURCE_UNREACHABLE"


class LedgerWriteError(DomainError):
    """The tamper-evident evidence-ledger row could not be durably written for a
    patient-linked plan — fail-closed by policy.

    Every patient-linked generated plan MUST have a signed, append-only audit row
    (integrity hash + grounding evidence + drug-safety + LLM provenance) before it
    can be marked `succeeded` and offered for delivery. If that row cannot be
    committed, the job fails rather than surface an unauditable plan; the doctor
    regenerates. (Case-history-only runs with no patient row legitimately skip the
    ledger and are unaffected.)"""

    code = "EVIDENCE_LEDGER_WRITE_FAILED"


class JobNotFound(DomainError):
    code = "JOB_NOT_FOUND"


class JobNotApprovable(DomainError):
    """A review decision (approve, reject, edit, approve-and-activate) refused.

    The outer code stays JOB_NOT_APPROVABLE (409). `reason` names the exact
    precondition (domain/approval_refusals.ApprovalRefusal) and `details` its
    machine values; the HTTP body sends the reason as its message. The English
    sentence stays on the exception for server logs only (v2-api-contract gap 2).
    """

    code = "JOB_NOT_APPROVABLE"

    def __init__(
        self,
        message: str = "",
        *,
        reason: str | None = None,
        details: dict | None = None,
        code: str | None = None,
    ):
        from app.features.plan_generation.domain.approval_refusals import ApprovalRefusal

        super().__init__(message, code=code)
        # An unknown reason is a programming error: ApprovalRefusal(...) raises.
        self.reason = ApprovalRefusal(reason or ApprovalRefusal.UNSPECIFIED).value
        self.details = dict(details or {})


class SignedArtifactMismatch(DomainError):
    """The generation artifact stored with a job no longer matches its own
    signature (§8.3), so nothing intact records what the pipeline produced.
    Permanent for that job: approval is refused, and the plan is generated again."""

    code = "SIGNED_ARTIFACT_MISMATCH"


class CriticalAckRequired(DomainError):
    """Plan has a CRITICAL per-patient safety condition (a "Block"-severity drug
    interaction) that the approving doctor must explicitly acknowledge before
    approval. Warn-Never-Block: acknowledging proceeds — never a permanent block.
    Parity with the legacy /plan-approval path's critical-acknowledgment gate."""

    code = "CRITICAL_ACK_REQUIRED"
    # THE ONE REVIEW-REFUSAL ENVELOPE (plan-review/1.0.0). The handler sends
    # {code, reason, message: reason, details} for an error that names a
    # reason; this one answered {code, message: <English>}, the only review
    # refusal a client could not localize by reason. The code is unchanged for
    # clients that read only it (web 8d958b71 localizes by `code`); the English
    # sentence stays on the exception for server logs.
    reason = "CRITICAL_ACK_REQUIRED"
    details: dict = {}


class PlanNotFound(DomainError):
    code = "PLAN_NOT_FOUND"


class PlanNotDeliverable(DomainError):
    """Plan is not approved or already delivered."""

    code = "PLAN_NOT_DELIVERABLE"


class VerificationCapacityExceeded(DomainError):
    """Complete verification cannot fit; no prefix may masquerade as coverage."""
    code = "VERIFICATION_CAPACITY_EXCEEDED"
    physical_call = False
