"""Presentation-layer DTOs for plan_v2 endpoints.

Kept separate from domain entities so the public API contract can evolve
without touching the use case.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.features.plan_generation.domain.case_history_limits import case_history_word_problem
from app.features.plan_generation.domain.entities import PlanLanguage


class GeneratePlanRequestDTO(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "patient_id": 42,
                "patient_gender": "female",
                "case_history_text": (
                    "72-year-old female, right total knee arthroplasty 5 days ago. "
                    "Weight-bearing as tolerated. Pain 4/10 at rest. ROM 0-70 degrees. "
                    "Lives alone; uses a walker indoors."
                ),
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
    # still bounded by BodySizeLimitMiddleware (HTTP 413).
    case_history_text: str = Field(min_length=20)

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
    document_ids: list[Annotated[int, Field(strict=True, gt=0)]] = Field(default_factory=list)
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


class EscalationReason(BaseModel):
    """Structured, PHI-free escalation reason. The frontend renders `code` via
    its own trilingual i18n table; `count`/`total` feed interpolation. `verdict`
    names the abstaining verdict for the `plan_withheld` reason (contraindicated /
    insufficient_information / evidence_unavailable)."""

    code: str
    count: int | None = None
    total: int | None = None
    verdict: str | None = None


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


class JobStatusResponse(BaseModel):
    # Observational lifecycle/SLO values; never a clinical execution deadline.
    timing: dict[str, Any] | None = None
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
    verdict: (
        Literal[
            "proceed",
            "caution",
            "insufficient_information",
            "contraindicated",
            "evidence_unavailable",
        ]
        | None
    ) = None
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
    created_at: str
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
    # (phases.{i}.exercises.{j}). An unanswered question refuses approval by
    # name — approving it silently made delivery fail later, with no control
    # left to the doctor.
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
    activated_edit_count: int
    approved_at: str
    delivered_at: str
    visibility_max_phase: int
    output_language: str
    replayed: bool = False


class RejectRequestDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=500)


class EditRequestDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    edited_result: dict[str, Any]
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
