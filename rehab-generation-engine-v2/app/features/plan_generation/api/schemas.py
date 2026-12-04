"""Presentation-layer DTOs for plan_v2 endpoints.

Kept separate from domain entities so the public API contract can evolve
without touching the use case.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator

from app.features.plan_generation.api.review_schemas import GenerationTiming, PlanReview

from app.features.plan_generation.domain.case_history_limits import case_history_word_problem
from app.features.plan_generation.domain.entities import PlanLanguage, Verdict

# application/generation_outcome.TERMINAL_OUTCOMES, the persisted job outcome (v1218).
TerminalOutcome = Literal["completed_four_language", "draft_incomplete", "stopped_technical"]


def _canonical_language(value: Any) -> Any:
    """Fold any accepted spelling to its canonical identifier; leave the rest to be refused."""
    matched = PlanLanguage.match(value) if isinstance(value, str) else None
    return matched.value if matched is not None else value


# ONE LOCALE IDENTITY AT EVERY INBOUND BOUNDARY (root NEW-3 / LOC-1). An input
# language field or query parameter accepts every spelling PlanLanguage knows
# (uz-Latn, uz-Cyrl, any case) and hands the route the canonical en/ru/uz/uz-cyrl;
# anything else is still a 422. The read API used to accept only the lowercase
# literals, so `?presentation_language=uz-Cyrl` was refused while submit accepted it.
CanonicalLanguage = Annotated[Literal["en", "ru", "uz", "uz-cyrl"], BeforeValidator(_canonical_language)]


# The most source documents one generation request may attach (N5). A
# transport bound, not a clinical one: the composer attaches one document today.
MAX_ATTACHED_DOCUMENTS = 50


class GeneratePlanRequestDTO(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "patient_id": 42,
                "patient_gender": "female",
                "case_history_text": "<the clinician's case history, 20 to 900 words>",
                "output_language": "uzbek",
                "clinician_override": False,
            }
        },
    )

    patient_id: int | None = None
    patient_gender: Literal["male", "female"] | None = None
    # Minimal pregnancy gate (S2): explicit pregnancy status. True → escalates
    # (drug/exercise pregnancy-contraindications need doctor review). None for a
    # female patient surfaces an "unconfirmed" reminder. Full DB-persisted
    # intake lands in S4.
    is_pregnant: bool | None = None
    # 20 to 900 WORDS (owner's rule, 2026-09-29), enforced here at admission and
    # never by truncation: domain/case_history_limits.py. Transport abuse is
    # still bounded by BodySizeLimitMiddleware (HTTP 413). No character
    # minimum: a `min_length` here answered text under 20 CHARACTERS with
    # pydantic's "at least 20 characters" before the word rule could run, so
    # the doctor was told a character count for a rule stated in words (FE-7).
    case_history_text: str

    @field_validator("case_history_text")
    @classmethod
    def _case_history_words(cls, value: str) -> str:
        problem = case_history_word_problem(value)
        if problem:
            raise ValueError(problem)
        return value
    # The doctor's explicit decision for each patient-label line the server
    # could not split (domain/patient_label_ambiguity.py), by the
    # `<source_id>#<line>#<digest>` keys a refused submission named; the digest
    # binds the decision to the line's exact text. `withhold`: generate without
    # the line. `release`: the doctor confirms the line holds no name or other
    # identifier, and it is sent as written. Admission refuses a request whose
    # sources hold such lines unless every one is decided exactly once.
    withhold_ambiguous_label_lines: list[
        Annotated[str, Field(pattern=r"^[A-Za-z0-9_:\-]{1,80}#[1-9][0-9]{0,5}#[0-9a-f]{20}$")]
    ] = Field(default_factory=list, max_length=200)
    release_ambiguous_label_lines: list[
        Annotated[str, Field(pattern=r"^[A-Za-z0-9_:\-]{1,80}#[1-9][0-9]{0,5}#[0-9a-f]{20}$")]
    ] = Field(default_factory=list, max_length=200)
    document_id: Annotated[int, Field(strict=True, gt=0)] | None = None
    # Additional sources supplement the legacy ID; none may be silently omitted.
    # Bounded (N5): each id costs an ownership read and a Patient360 source
    # capture before admission, so an unbounded list was unbounded work per
    # request. Over the bound the request is refused (422), never truncated.
    document_ids: list[Annotated[int, Field(strict=True, gt=0)]] = Field(
        default_factory=list, max_length=MAX_ATTACHED_DOCUMENTS
    )
    # Any spelling PlanLanguage recognises, in any case. This was a literal
    # list that duplicated the domain's alias table and disagreed with it: it
    # held "uz-cyrl" but not the BCP 47 "uz-Cyrl" the frontend sends, so every
    # Uzbek-Cyrillic doctor was refused with 422 on submit. The domain owns the
    # aliases now; this only declares that a tag is required to name one.
    output_language: str | None = None
    # The language the CLINICIAN reads, which is not the language the plan is
    # written in. A plan is written for the patient; abstention_reason is written
    # for the doctor, telling them why no plan could be produced and what to
    # resolve. Without this the refusal inherits the patient's language: measured
    # across an 8-case corpus, an English and a Russian case both returned their
    # safety reasoning in Uzbek, and the Uzbek-Cyrillic cases returned it in
    # Latin script. Optional, so an older client is unchanged.
    clinician_language: str | None = None

    @field_validator("output_language", "clinician_language")
    @classmethod
    def _known_language(cls, value: str | None) -> str | None:
        """Refuse a tag no language answers to.

        Silence would be worse than an error here: the domain's lenient reader
        turns anything it does not recognise into Uzbek, so a typo would ship a
        patient a plan in a language nobody chose.
        """
        if value is None:
            return None
        if PlanLanguage.match(value) is None:
            raise ValueError(
                "must name a supported language (en, ru, uz, uz-Cyrl — or their long forms)"
            )
        return value

    clinician_override: bool = False
    # THE DOCTOR'S EXPLICIT REGENERATE (decision HX C-C4, D-16, A F8#12). An
    # identical request (same case, chart snapshot, language and policy) whose
    # plan succeeded is answered by that plan with no paid call; only this flag
    # buys a new run of the same input. Not clinical input: never part of the
    # request's identity.
    regenerate: bool = False
    # OWNER EXPERIMENT (2026-10-16, application/generation_strategy.py): the strategy
    # this request runs under. `three_stage` (the default) is the production
    # contract everywhere; `single_llm` is admitted server-side only on staging for
    # an allow-listed synthetic patient. Part of the request's identity (hash) when
    # named, so an identical case under another strategy is never answered by the
    # other strategy's plan.
    generation_strategy: Literal["three_stage", "single_llm"] = "three_stage"


class EscalationReason(BaseModel):
    """Structured, PHI-free escalation reason. The frontend renders `code` via
    its own trilingual i18n table; `count`/`total` feed interpolation. `verdict`
    names the abstaining verdict for the `plan_withheld` reason (contraindicated /
    insufficient_information / evidence_unavailable)."""

    code: str
    count: int | None = None
    total: int | None = None
    verdict: str | None = None
    # "critical" (render red) | "attention" (amber); application/alert_severity.
    alert_severity: str | None = None


class JobEnqueuedResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "job_id": "1eff40b9fc644b64b3709c125ebc44ab",
                "status": "queued",
            }
        }
    )

    job_id: str
    status: Literal[
        "queued",
        "running",
        "succeeded",
        "failed",
        "cancelled",
        "approving",
        "approved",
        "rejected",
        "needs_clinician_input",
    ]
    replayed: bool = False
    joined: bool = False
    # The answer is the plan an identical earlier request produced (C-C4): no
    # new generation ran. The doctor's Regenerate sends `regenerate: true`.
    reused: bool = False
    # NEVER-FAIL d34: attachments left out of this generation (not this
    # patient's, missing, or without extracted text). Ids only; the plan names
    # them again as Doctor Attention (CLINICAL_DOCUMENT_NOT_ATTACHED).
    documents_not_attached: list[int] = Field(default_factory=list)


class DispatchRecoveryObservation(BaseModel):
    scope: Literal["retained_checkpoint_and_call_ledger"]
    checkpoint_state: Literal["observed", "not_recorded", "unknown"]
    checkpoint_pending_calls: int | None
    state: Literal[
        "in_flight",
        "unresolved",
        "confirmed",
        "unknown",
        "none_observed",
        "settled_historical",
        # Reserved calls without an answer, past the moment they could be in
        # flight: possibly billed, never replayed; the patient is released.
        "abandoned",
        # Every uncertain dispatch was proven never sent (no reservation).
        "not_dispatched",
    ]
    owner_action: Literal["operator_reconciliation", "doctor_retry", "new_generation", "none"]
    # When the latest reserved call without an answer can no longer be in
    # flight (ISO 8601): the patient's next generation is admitted from then.
    in_flight_until: str | None = None
    replay_authorized: Literal[False] = False


class ProviderSelectionState(BaseModel):
    """The vendor decision of one generation attempt (provider_selection.py)."""

    configured: str
    effective: str
    reason: Literal["primary_available", "primary_schema_ineligible", "primary_models_unavailable"]
    substituted: bool
    # Stage -> the adapter's own reasons its contract cannot be served
    # (anthropic_provider.claude_wire_problems); empty unless schema-ineligible.
    stage_problems: dict[str, list[str]] = {}
    decided_at: str


class WatchdogVerdict(BaseModel):
    """One invariant the post-job watchdog found violated (application/watchdog.py)."""

    check: str
    severity: Literal["BLOCK", "ATTENTION", "INFO"]
    detail: str = ""
    evidence: list[str] = []
    first_bad_state: str = ""
    owner: str = ""
    hypothesis: str = ""
    issue_key: str


class WatchdogState(BaseModel):
    """The post-job watchdog's durable verdict on this job's persisted records
    (its `watchdog_audit` event): deterministic checks, no provider call. A
    BLOCK release is the WATCHDOG_BLOCK approval refusal."""

    contract_version: str
    audited_at: str
    release: Literal["BLOCK", "CLEAR"]
    blocking: int
    attention: int = 0
    verdicts: list[WatchdogVerdict] = []
    issue_keys: list[str] = []
    gaps: list[str] = []
    source: str = "worker"
    revision: int = 0
    # The build that wrote the job row (runtime_identity), so every verdict names
    # the exact commit and image it judged (directive 2026-10-16 §6).
    engine_commit: str | None = None
    image_id: str | None = None
    summary_written: bool | None = None


class JobPollCondition(BaseModel):
    """Limited retained-ledger observation; no clinical or full-lifecycle attestation."""

    version: Literal[1] = 1
    scope: Literal["retained_call_ledger"] = "retained_call_ledger"
    history_coverage: Literal["retained_only", "incomplete"]
    observed_at: str
    snapshot_state: Literal["observed", "unknown"]
    reserved_calls: int | None
    physical_call_limit: int
    remaining_calls: int | None
    physical_budget: Literal["within", "exceeded", "unknown"]
    stage_ownership: Literal["recognized", "unrecognized", "unknown"]
    logical_stage_count: int | None
    recorded_pending_calls: int | None
    dispatch_recovery: DispatchRecoveryObservation | None = None
    reasons: list[
        Literal[
            "dispatch_unresolved",
            "checkpoint_unknown",
            "ledger_unavailable",
            "reservation_count_unavailable",
            "snapshot_changed",
            "unrecognized_stage",
            "history_incomplete",
        ]
    ]


class GenerationCompletion(BaseModel):
    """Current four-language evidence; job success alone only proves a saved draft."""

    contract_version: Literal["generation-completion/1.0.0"]
    state: Literal["complete", "incomplete", "unavailable"]
    draft_available: bool
    # False when the result holds no plan (an empty technical-stop draft): no
    # locale is READY and no draft is available to present (staging bbc6df55).
    plan_available: bool | None = None
    master_revision: str | None
    required_languages: list[str]
    ready_languages: list[str]
    locale_states: dict[str, Literal["READY", "MISSING", "UNVERIFIED", "BUDGET_EXHAUSTED", "STALE", "INVALID"]]
    reasons: list[str]
    # Decision 2 (2026-10-16): per delivered language, the sentences held because the
    # verifier did not confirm them; the draft is never "complete" while one is held.
    held_sentences: dict[str, int] = {}
    initial_generation_complete: bool | None


class JobWaitAuthority(BaseModel):
    refused_at: str
    source: str | None = None
    reasons: list[str] = Field(default_factory=list)


class JobWaitState(BaseModel):
    """Why a queued job is waiting (jobs/ai_service_wait.wait_state). Codes only.

    `hold_class` says what waiting can do: `operator_hold` is never healed by
    waiting (an operator must act, e.g. SOURCE_PERMISSION_REQUIRED) while the
    one submission deadline keeps running; `transient` is expected to heal.
    """

    code: str
    hold_class: Literal["operator_hold", "internal", "transient"]
    heals_by_waiting: bool
    waits: int
    retry_at: str | None = None
    # A refused source authority's codes (source/dataset, evaluator reasons,
    # refusing check): which permission an administrator must grant.
    authority: JobWaitAuthority | None = None


JobVerdict = Literal[tuple(v.value for v in Verdict)]  # type: ignore[valid-type]


class JobStatusResponse(BaseModel):
    generation_completion: GenerationCompletion | None = None
    # Observational lifecycle/SLO values; never a clinical execution deadline.
    # Typed since plan-review/1.0.0 (review_schemas.GenerationTiming): the same
    # keys as before, now declared, so the published contract states them.
    timing: GenerationTiming | None = None
    # THE PLAN-REVIEW CONTRACT (review_schemas.PlanReview): readiness from the
    # function the approve route raises from, one decision queue, counts from
    # it, media state and dose field semantics per exercise. Computed on read;
    # None only for a body built without it (an older caller of this model).
    review: PlanReview | None = None
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "job_id": "1eff40b9fc644b64b3709c125ebc44ab",
                "status": "succeeded",
                "progress_step": "done",
                "result": {
                    "plan_metadata": {"diagnosis_short": "Post-TKR rehab"},
                    "phases": [],
                },
                "error_code": None,
                "error_message": None,
                "created_at": "2026-05-05T12:00:00+00:00",
                "started_at": "2026-05-05T12:00:01+00:00",
                "completed_at": "2026-05-05T12:00:42+00:00",
            }
        }
    )

    job_id: str
    status: Literal[
        "queued",
        "running",
        "succeeded",
        "failed",
        "cancelled",
        "approving",
        "approved",
        "rejected",
        "needs_clinician_input",
    ]
    progress_step: str
    episode_status: str | None = None
    condition: JobPollCondition | None = None
    escalation_level: str | None = None
    # Union tolerates legacy string rows stored before the structured contract
    # (pending-plans inbox can surface old jobs); new jobs are EscalationReason.
    escalation_reasons: list[EscalationReason | str] = Field(default_factory=list)
    # Full verdict vocabulary — an emergency fail-closed abstention
    # (contraindicated / insufficient_information / evidence_unavailable) must
    # reach the doctor's job status + inbox badge UNCHANGED. Narrowing this to
    # proceed|caution forced the route to collapse abstentions to "caution",
    # silently downgrading an emergency stop to a mild caution chip.
    # The domain's vocabulary itself (one source of truth): technical_interruption
    # included, so a technical stop is never forced into a clinical word.
    verdict: JobVerdict | None = None
    is_actionable: bool | None = None
    # Self-stated condition, returned on EVERY status read. `liveness == "stuck"`
    # on a queued/running job means nothing is executing it -- the failure mode
    # that was previously invisible and could only be found by waiting.
    liveness: Literal["live", "stuck", "terminal", "unknown"] = "unknown"
    worker_id: str | None = None
    heartbeat_age_seconds: float | None = None
    attempt_count: int = 0
    # Per-stage cost/latency profile of THIS run (RC-46). PHI-free: stage
    # names, call counts, tokens, milliseconds, dollars. Present on every
    # terminal status, failures included, so 'which stage is slow' is a query
    # rather than an archaeology exercise across container logs.
    stage_usage: dict[str, dict[str, float | bool | None]] | None = None
    # WALL-CLOCK TIMING WHILE THE RUN IS STILL RUNNING.
    #
    # `stage_usage` above is written once, in the worker's terminal `finally`,
    # so it is null for the entire life of a generation -- exactly when the
    # doctor watching a three-minute authoring call needs to see that something
    # is happening. This is read from the call ledger instead, where a row
    # exists from the moment a call starts, so it is a durable fact rather than
    # a stopwatch in the browser and it survives a reload or a different
    # machine. PHI-free: stage name, state, timestamps, seconds, call count.
    stage_timeline: list[dict[str, Any]] = Field(default_factory=list)
    clinical_stages: list[dict[str, Any]] = Field(default_factory=list)
    # Derived from the durable per-stage ledger, including failed attempts.
    # Null means legacy/unavailable accounting, never a claim of zero usage.
    cost_is_partial: bool | None = None
    unknown_usage_calls: int | None = Field(default=None, ge=0)
    # C3: the three phases, always present, from the durable stage timeline and
    # step: [{id: understanding|constructing|verifying,
    #         state: pending|active|done|failed|skipped, started_at, completed_at}].
    phases: list[dict[str, Any]] | None = None
    # The assigned patient this job was for. The doctor's screens are three —
    # case input, progression, generated plan — and a run that produced no
    # plan returns from the progression to the case input FOR THE SAME
    # PATIENT. Without this the client had to hold the patient in navigation
    # state, which a refresh or a deep link does not carry.
    patient_id: int | None = None
    # The rehab plan an approval wrote (HX AGENT-E E-05..E-08). After approval
    # the job was the only thing a reloaded or deep-linked screen held, and its
    # read named no plan, so nothing led from the approved job to the patient's
    # plan. None until approved.
    plan_id: int | None = None
    # Language of the PLAN BODY, not of the reader's interface. The two differ
    # whenever a clinician reviews in one language a plan written for the
    # patient in another; without this the client cannot tell the reader which
    # is which, and the screen mixes scripts with no explanation.
    output_language: str | None = None
    # A plan the clinician has edited is no longer what the generator produced.
    # The screen must be able to say so, and to offer the original for
    # comparison, on an artifact that declares ai_generated=true.
    edit_count: int = 0
    has_original_result: bool = False
    result: dict[str, Any] | None = None
    error_code: str | None = None
    # WHICH KIND of stop this was: transient | validation | clinical | data.
    #
    # Computed on every failure (`job_repo.mark_failed` ->
    # `generation_episode.class_for_code`) and stored since v7 -- and until now
    # it never left the database: `failure_class` appeared ZERO times in this
    # schema and in routes.py.
    #
    # The cost of that is not cosmetic. `LATERALITY_MISMATCH` is a wrong-side
    # never-event, classified `clinical`, and the doctor saw the same red
    # "stopped before a plan was written" pill as an UNEXPECTED_ERROR crash --
    # beside a retry affordance. Retrying a laterality contradiction is exactly
    # the wrong clinical action. The canonical spec (section 19) requires
    # CLINICAL REVIEW REQUIRED and TECHNICAL FAILURE to be distinct states and
    # never conflated; this field is what makes them distinguishable.
    #
    # None on success, and None for a code with no known class -- an unknown
    # code is reported as unknown rather than guessed into a bucket.
    failure_class: Literal["transient", "validation", "clinical", "data"] | None = None
    # C3: added fields, backward compatible. `outcome_kind` is `clinical` only
    # when the job is held for the doctor; a failed job is `technical`, and
    # `retryable` says whether POST /jobs/{id}/retry can help (C5).
    outcome_kind: Literal["clinical", "technical"] | None = None
    retryable: bool | None = None
    # When the server read this record, ISO-8601 (program C3).
    server_time: str | None = None
    # The server's suggested next poll delay; absent once the job is terminal.
    poll_after_ms: int | None = None
    # Operator-facing technical cause chain. `error_message` stays generic for the
    # doctor; this says WHICH provider, WHICH deadline, WHICH SDK error, so a
    # failure is diagnosable from the API instead of unreachable container logs.
    error_detail: str | None = None
    error_message: str | None = None
    # WHAT THE RUN CAN SAY ABOUT ITSELF WITHOUT AN OUTCOME: the stage it
    # reached, which stages it started, their elapsed milliseconds, the failure
    # code and stage, and which attempt this was.
    #
    # Every ending except success used to be silent here. The worker builds this
    # report on the failure and clinical-pause paths and writes it to the row,
    # and `failure_trace` appeared ZERO times in this schema and in routes.py —
    # so a held or failed job, the two most in need of explanation, could only
    # be diagnosed by someone with a database session. Reading job 861d026e
    # through the deployed API on 2026-09-07 returned no such field at all.
    #
    # PHI-free by construction: stage names, milliseconds, codes and counts —
    # the same class of content as `phases` and `stage_usage` beside it.
    self_report: dict[str, Any] | None = None
    # Every read's own statement of whether its projections agree
    # (application/job_truth.self_check, contract job-self-check/1):
    # {contract_version, consistent, violations[{invariant, fields, detail}]}.
    # Codes, field names and states only; no clinical text.
    self_check: dict[str, Any] | None = None
    created_at: str
    configuration_hold: Literal["clinical_policy_approval_required"] | None = None
    # Present only while the job waits (progress_step waiting_for_ai_service):
    # the cause as a code, so the screen states the truth (an operator hold is
    # not "the AI service is slow"), with the deadline below it keeps spending.
    wait: JobWaitState | None = None
    # What the run reached, persisted with the result (v1218,
    # application/generation_outcome). A saved doctor draft keeps
    # `status: succeeded` for every historical client; this says whether it is
    # a completed four-language plan, a draft to complete, or a technical stop.
    # Null while the job is not settled (queued, running, held, failed, cancelled).
    outcome: TerminalOutcome | None = None
    # OWNER EXPERIMENT (2026-10-16): the strategy the job ran under, stated on every
    # read so the review screen never has to guess (generation_strategy.py).
    generation_strategy: Literal["three_stage", "single_llm"] = "three_stage"
    # THE VENDOR DECISION (provider_selection.py): the vendor the owner
    # configured, the vendor that served this job, and why they differ when
    # they do. From the job's own durable event; null for a job that never
    # reached a worker (queued) or predates the record.
    provider_selection: ProviderSelectionState | None = None
    # THE WATCHDOG VERDICT (watchdog_audit.py): null until the post-job audit ran.
    watchdog: WatchdogState | None = None
    generation_deadline_at: str | None = None
    started_at: str | None = None
    completed_at: str | None = None


# ──────────────────────────────────────────────────────────────────────────
# Approval / delivery DTOs (Stage K)
# ──────────────────────────────────────────────────────────────────────────


class FindingDispositionDTO(BaseModel):
    """The doctor's decision on one safety finding (ids come from the job read)."""

    model_config = ConfigDict(extra="forbid")
    finding_id: str = Field(min_length=1, max_length=32)
    disposition: Literal["acknowledged", "amended", "stopped"]
    note: str | None = Field(default=None, max_length=500)


class ApproveRequestDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_master_revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    note: str | None = Field(default=None, max_length=2000)
    # One disposition per safety finding: acknowledged, amended (the plan was
    # changed to answer it) or stopped (approval is refused by name). The
    # server requires a disposition for every finding the plan carries.
    finding_dispositions: list[FindingDispositionDTO] = Field(default_factory=list, max_length=100)
    # Doctor's explicit acknowledgment of a CRITICAL per-patient safety condition
    # (e.g. a "Block"-severity drug interaction). Required to approve such a plan;
    # never permanently blocks (acknowledging proceeds). Mobile/web parity.
    critical_safety_acknowledged: bool = Field(default=False)
    # THE REVISION THE DOCTOR REVIEWED. The client sends the edit_count it
    # loaded; an approval whose count no longer matches the job is refused, so
    # a late edit (another tab, a slow save) can never be approved unseen.
    # Older clients must reload and submit the reviewed revision explicitly;
    # omission cannot authorize content changed by another tab.
    expected_edit_count: int = Field(ge=0)
    # Exercises the server asked about (media_state DOCTOR_MAY_ADD) that the
    # doctor accepts WITHOUT a demonstration video, by claim path
    # (phases.{i}.exercises.{j}). An unanswered question never blocks (RG-5):
    # approval closes it as approved without a video
    # (`closed_at_approval_without_video` on the binding), which is recorded
    # apart from this explicit acceptance.
    media_accepted_without_video: list[str] = Field(default_factory=list, max_length=200)


class ApproveActivateRequestDTO(ApproveRequestDTO):
    # This route intentionally requires the exact patient and reviewed draft.
    expected_patient_id: int = Field(ge=1)
    expected_edit_count: int = Field(ge=0)


class ApproveActivateResponse(BaseModel):
    job_id: str
    plan_id: int
    patient_id: int
    status: Literal["delivered"] = "delivered"
    version_number: float
    reviewed_edit_count: int
    # Always equal to reviewed_edit_count: approval records the review with
    # counts_as_edit=False (activate_use_case.receipt_contract_problem).
    activated_edit_count: int
    approved_at: str
    delivered_at: str
    visibility_max_phase: int
    # The plan's languages (activate_use_case.RECEIPT_LANGUAGES), not any string.
    output_language: Literal["en", "ru", "uz", "uz-cyrl"]
    replayed: bool = False


class RejectRequestDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=500)


class EditRequestDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    edited_result: dict[str, Any]
    edited_language: CanonicalLanguage | None = None
    expected_master_revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    registry_selections: dict[str, str] = Field(default_factory=dict, max_length=20)
    # The revision the doctor was editing. REQUIRED: the write is refused
    # (409) if the job has moved on. It was optional "for older clients", and
    # on staging (2026-09-29, job 825c8e86) two sessions of one doctor that
    # both omitted it saved revisions 3 and 4 - the second, from a stale
    # document, silently erased the first. No client in the repository omits
    # it (the web editor always quotes job.edit_count), so the optional form
    # only kept that silent-overwrite path open.
    expected_edit_count: int = Field(ge=0)


class ApproveResponse(BaseModel):
    job_id: str
    plan_id: int
    patient_id: int
    status: Literal["approved"]
    approved_at: str
    # What was written to rehab_plans.output_language, reported back so the
    # persistence hop is observable over HTTP instead of only in the database.
    output_language: str = ""


class RejectResponse(BaseModel):
    job_id: str
    status: Literal["rejected"]
    rejected_at: str
    rejection_reason: str | None = None


class EditResponse(BaseModel):
    job_id: str
    edit_count: int
    status: Literal["succeeded"]


class PresentationRefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_master_revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class PresentationAttestationRequest(BaseModel):
    """B2: the doctor's sentences for the paths a language could not present, for one independent check."""
    model_config = ConfigDict(extra="forbid")
    expected_master_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    texts: dict[str, str] = Field(min_length=1, max_length=200)


class PresentationRefreshResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: str
    job_id: str
    master_revision: str
    status: Literal["queued", "running", "succeeded", "failed", "stale", "expired"]
    created_at: str
    deadline_at: str
    completed_at: str | None = None
    # A refresh translates in chunks: dispatch_budget.MAX_PRESENTATION_CALLS.
    calls_recorded: int = Field(ge=0)
    max_calls: int = Field(ge=1)
    cost_usd: float | None = Field(default=None, ge=0)
    cost_is_partial: bool
    error_code: str | None = None
    retryable: Literal[False] = False


class DeliverResponse(BaseModel):
    plan_id: int
    patient_id: int
    delivered_at: str
    visibility_max_phase: int
    replayed: bool = False


class JobListItemDTO(BaseModel):
    """One row in the doctor's pending-plans inbox."""

    job_id: str
    patient_id: int | None = None
    status: str
    # The same persisted outcome as the job read (v1218): a list row never
    # presents a draft or a technical stop as a plan.
    outcome: TerminalOutcome | None = None
    created_at: str
    verdict: str | None = None
    escalation_level: str | None = None
    plan_id: int | None = None
    # Failure context belongs in the recovery list, not only the detail route.
    # Otherwise a doctor returning after refresh sees merely "failed" and has
    # no discoverable next action.
    progress_step: str | None = None
    error_code: str | None = None
    error_message: str | None = None


class JobListResponse(BaseModel):
    total: int
    items: list[JobListItemDTO]
    limit: int = Field(ge=1, le=100)
    has_next: bool
    # Opaque keyset continuation. Null is an explicit end-of-collection signal.
    next_cursor: str | None = None
