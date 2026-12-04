"""Typed plan-review contract: `review` and `timing` on the job read, and the refusal envelope.

The published JSON Schema (contract/plan-review.schema.json) is generated from
these models by scripts/build_plan_review_contract.py; the contract tests fail
when a response drifts from it or the committed file drifts from the models.

Every refusal reason's `details` has one declared shape (REFUSAL_DETAILS). The
same shape types a readiness blocker of that reason, so a blocker read on GET
and the refusal the approve route answers carry identical machine values.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, create_model, model_serializer

from app.features.plan_generation.application.approval_readiness import CRITICAL_ACK_REQUIRED
from app.features.plan_generation.application.review_exercises import MEDIA_STATES
from app.features.plan_generation.domain.media_lifecycle import MediaLifecycle, QuarantineReason
from app.features.plan_generation.application.review_queue import KINDS
from app.features.plan_generation.domain.approval_refusals import ApprovalRefusal as R

_Strict = ConfigDict(extra="forbid")


# ── refusal details, one shape per reason ─────────────────────────────────────
class NoDetails(BaseModel):
    model_config = _Strict


class HeldSentencesDetails(BaseModel):
    """Decision 2 (2026-10-16): a delivered language holds sentences the verifier did not confirm."""
    model_config = _Strict
    language: Literal["ru", "uz", "uz-cyrl"]
    paths: list[str]


class PresentationDetails(BaseModel):
    model_config = _Strict
    language: Literal["en", "ru", "uz", "uz-cyrl"]
    state: Literal["MISSING", "UNVERIFIED", "BUDGET_EXHAUSTED", "STALE", "INVALID"]
    # A-04 (wave 5): a language whose doctor-facing review texts are not presented in it (Fable audit 7 F1).
    scope: Literal["doctor_review"] | None = None

    @model_serializer(mode="wrap")
    def _scope_only_when_stated(self, handler):
        # The read and the approve refusal state the same details: an unset scope is not a value.
        data = handler(self)
        if isinstance(data, dict) and data.get("scope") is None:
            data.pop("scope", None)
        return data


class StatusDetails(BaseModel):
    model_config = _Strict
    status: Optional[str] = None


class EpisodeDetails(BaseModel):
    model_config = _Strict
    episode_status: Optional[str] = None


class RevisionDetails(BaseModel):
    model_config = _Strict
    current_revision: Optional[int] = None
    reviewed_revision: Optional[int] = None


class PathsDetails(BaseModel):
    model_config = _Strict
    paths: list[str]


class PathDetails(BaseModel):
    model_config = _Strict
    path: str


class VerdictDetails(BaseModel):
    model_config = _Strict
    verdict: str


class CodesDetails(BaseModel):
    model_config = _Strict
    codes: list[str]


class ViolationsDetails(BaseModel):
    model_config = _Strict
    violations: list[str]


class FindingIdsDetails(BaseModel):
    model_config = _Strict
    finding_ids: list[str]


class ValidationDetails(BaseModel):
    """The first schema error as machine values (approval_use_case._validation_details)."""

    model_config = _Strict
    loc: list[str]
    type: str


class OpenDetails(BaseModel):
    """UNSPECIFIED: raised by code outside the catalogue; its details are not declared."""

    model_config = ConfigDict(extra="allow")


REFUSAL_DETAILS: dict[str, type[BaseModel]] = {
    R.PRESENTATION_NOT_READY.value: PresentationDetails,
    R.PRESENTATION_TEXT_HELD.value: HeldSentencesDetails,
    R.MASTER_EDIT_REQUIRED.value: NoDetails,
    R.STALE_MASTER_REVISION.value: NoDetails,
    R.WRONG_STATE.value: StatusDetails,
    R.ALREADY_APPROVED.value: StatusDetails,
    R.PLAN_REJECTED.value: StatusDetails,
    R.NO_GENERATED_PLAN.value: NoDetails,
    R.EPISODE_NOT_CURRENT.value: EpisodeDetails,
    R.REVIEWED_REVISION_REQUIRED.value: NoDetails,
    R.STALE_REVISION.value: RevisionDetails,
    R.APPROVAL_CLAIM_REFUSED.value: NoDetails,
    R.APPROVAL_CLAIM_LOST.value: NoDetails,
    R.PLAN_INCOMPLETE.value: PathsDetails,
    R.DRAFT_HAS_NO_PLAN.value: VerdictDetails,
    R.NO_EXERCISE.value: NoDetails,
    R.REQUIRED_SECTION_BLANK.value: PathsDetails,
    R.TIMELINE_UNCONFIRMED.value: PathsDetails,
    R.EXERCISE_DRAFT_UNCONFIRMED.value: PathsDetails,
    R.DISCLOSURE_UNCONFIRMED.value: PathsDetails,
    R.SOURCE_PREPARATION_UNREVIEWED.value: CodesDetails,
    R.SELF_CHECK_UNREVIEWED.value: ViolationsDetails,
    R.ACUTE_REVIEW_UNDECIDED.value: NoDetails,
    R.WATCHDOG_BLOCK.value: CodesDetails,
    R.FINDING_DISPOSITION_MISSING.value: FindingIdsDetails,
    R.FINDING_STOPPED.value: FindingIdsDetails,
    R.FINDING_DISPOSITION_UNKNOWN_FINDING.value: FindingIdsDetails,
    R.FINDING_DISPOSITION_DUPLICATE.value: FindingIdsDetails,
    R.FINDING_DISPOSITION_INVALID.value: FindingIdsDetails,
    R.FINDING_DISPOSITION_INVALIDATED.value: FindingIdsDetails,
    R.EDIT_SCHEMA_INVALID.value: ValidationDetails,
    R.DOCTOR_PLAN_INCOMPLETE.value: ValidationDetails,
    R.DOSE_TIME_INVALID.value: PathsDetails,
    R.MEDICATION_TIMING_UNCONFIRMED.value: PathsDetails,
    R.MEDICATION_TIMING_CONTRADICTORY.value: PathsDetails,
    R.VIDEO_NOT_CONFIRMED.value: NoDetails,
    R.ACUTE_REVIEW_NOT_REQUIRED.value: NoDetails,
    R.ACUTE_DECISION_INVALID.value: NoDetails,
    R.ACUTE_NOTE_REQUIRED.value: NoDetails,
    R.REGISTRY_SELECTION_UNAVAILABLE.value: NoDetails,
    R.REGISTRY_EXERCISE_NOT_AVAILABLE.value: PathDetails,
    R.SELECTION_POSITION_MISSING.value: PathDetails,
    R.SELECTION_POSITION_INVALID.value: PathDetails,
    R.REGISTRY_SELECTION_UNBINDABLE.value: PathDetails,
    R.REGISTRY_SELECTION_INVALID_DRAFT.value: ValidationDetails,
    R.MEDIA_REVIEW_CHANGED.value: NoDetails,
    R.PATIENT_MISMATCH.value: NoDetails,
    R.ACTIVATION_DECISION_CONFLICT.value: NoDetails,
    R.ACTIVATION_RECEIPT_MISMATCH.value: NoDetails,
    R.ACTIVATION_INCOMPLETE.value: NoDetails,
    R.UNSPECIFIED.value: OpenDetails,
}


def _refusal_model(reason: str) -> type[BaseModel]:
    return create_model(
        f"Refusal_{reason}",
        __config__=_Strict,
        code=(Literal["JOB_NOT_APPROVABLE"], ...),
        reason=(Literal[reason], ...),  # type: ignore[valid-type]
        message=(Literal[reason], ...),  # type: ignore[valid-type]
        details=(REFUSAL_DETAILS[reason], ...),
    )


class CriticalAckRefusal(BaseModel):
    """The 409 body of CriticalAckRequired: the same envelope, its own outer code."""

    model_config = _Strict
    code: Literal["CRITICAL_ACK_REQUIRED"]
    reason: Literal["CRITICAL_ACK_REQUIRED"]
    message: Literal["CRITICAL_ACK_REQUIRED"]
    details: NoDetails


# The 409 body of every review refusal (api/exception_handlers.py): every
# JobNotApprovable reason and the critical acknowledgement.
RefusalEnvelope = Annotated[
    Union[(*(_refusal_model(reason) for reason in REFUSAL_DETAILS), CriticalAckRefusal)],  # type: ignore[misc]
    Field(discriminator="reason"),
]


# ── readiness ────────────────────────────────────────────────────────────────
Resolution = Literal["job_state", "reload", "edit", "review_record", "approval_request"]
BLOCKER_DETAILS: dict[str, type[BaseModel]] = {
    **{reason: model for reason, model in REFUSAL_DETAILS.items() if reason != R.UNSPECIFIED.value},
    CRITICAL_ACK_REQUIRED: NoDetails,
}


def _blocker_model(reason: str) -> type[BaseModel]:
    return create_model(
        f"Blocker_{reason}",
        __config__=_Strict,
        reason=(Literal[reason], ...),  # type: ignore[valid-type]
        details=(BLOCKER_DETAILS[reason], ...),
        resolution=(Resolution, ...),
    )


ReviewBlocker = Annotated[
    Union[tuple(_blocker_model(reason) for reason in BLOCKER_DETAILS)],  # type: ignore[misc]
    Field(discriminator="reason"),
]


class Readiness(BaseModel):
    model_config = _Strict
    approvable: bool
    ready_for_decision: bool
    revision: int
    blockers: list[ReviewBlocker]


# ── decision queue ───────────────────────────────────────────────────────────
Severity = Literal["critical", "attention", "none"]
DecisionKind = Literal[KINDS]  # type: ignore[valid-type]
BlockingReason = Literal[tuple(BLOCKER_DETAILS)]  # type: ignore[valid-type]
Action = Literal[
    "permit_activation", "reject", "acknowledge", "acknowledged", "amended", "stopped",
    "edit", "confirm", "replace", "remove", "record_review", "accept_default", "set_date",
]


# domain/review_gate: safety_decision (a patient-safety concern the doctor
# decides), editable_field (content edited in place, confirmed by approving),
# record (shown, never a task). Only a safety_decision item - or an integrity
# gate on required content - can block approval.
Gate = Literal["safety_decision", "editable_field", "record"]


class DecisionItem(BaseModel):
    model_config = _Strict
    id: str
    kind: DecisionKind
    gate: Gate
    code: str
    severity: Severity
    outcome: Optional[str]
    blocks_approval: bool
    blocking_reason: Optional[BlockingReason]
    targets: list[str]
    finding_ids: list[str]
    allowed_actions: list[Action]
    current_decision: Optional[dict[str, Any]]
    revision: int
    details: dict[str, Any]


class Counts(BaseModel):
    model_config = _Strict
    total: int
    blocking: int
    decided: int
    by_severity: dict[Severity, int]
    by_kind: dict[DecisionKind, int]
    by_gate: dict[Gate, int]
    # The read-only notes (UI-R9): never decisions, never tasks.
    notes: int
    notes_by_gate: dict[Literal["editable_field", "record"], int]


# ── exercises: media and dose field semantics ────────────────────────────────
class ExerciseMedia(BaseModel):
    model_config = _Strict
    # The media lifecycle (domain/media_lifecycle, owner media rules 2026-10-11).
    status: MediaLifecycle
    # Why a doctor-provided URL is quarantined; null otherwise.
    quarantine_reason: Optional[QuarantineReason]
    # Legacy projection of `status` (media_lifecycle.legacy_state) for older clients.
    state: Literal[MEDIA_STATES]  # type: ignore[valid-type]
    # A reviewed registry video exists but native delivery refused it
    # (registry_binding.NATIVE_MEDIA_REASON_CODES); null otherwise.
    delivery_reason: Optional[Literal[
        "NATIVE_MEDIA_ADMISSION_UNAVAILABLE", "NATIVE_MEDIA_SOURCE_AUTHORITY_UNAVAILABLE",
        "NATIVE_MEDIA_STORAGE_UNAVAILABLE", "NATIVE_MEDIA_REVIEW_CHANGED",
    ]]
    label: Optional[str]
    candidate_url: Optional[str]
    accepted_without_video: bool


class DoseField(BaseModel):
    """One prescription field: its value, what its blank means, its unit.

    `missing` only when the authoring schema does not allow the blank for this
    exercise (dose_applicability); a schema-allowed blank is `not_stated_ok`.
    """

    model_config = _Strict
    value: Optional[Union[int, float, str]]
    state: Literal["stated", "missing", "not_applicable", "not_stated_ok"]
    unit: Literal["count", "second", "minute", "days_per_week", "nrs_0_10", "text"]
    reason: Optional[str] = None


class ExerciseSemantics(BaseModel):
    model_config = _Strict
    path: str
    registry_id: Optional[str]
    media: ExerciseMedia
    dose: dict[str, DoseField]


class PlanField(BaseModel):
    model_config = _Strict
    path: str
    unit: Literal["iso_date", "week", "weekday"]
    state: Literal["stated", "not_applicable", "missing", "default_on_approval"]


class PlanReview(BaseModel):
    model_config = _Strict
    contract_version: Literal["plan-review/1.2.0"]
    revision: int
    readiness: Readiness
    # Decisions only: a safety decision, or an item approval is refused on (UI-R9).
    decision_queue: list[DecisionItem]
    # Every other review record, read-only (editable content, audit records).
    notes: list[DecisionItem]
    counts: Counts
    exercises: list[ExerciseSemantics]
    plan_fields: list[PlanField]


# ── timing (application/generation_timing.py) ────────────────────────────────
class GenerationTiming(BaseModel):
    """Observational lifecycle timing from durable transitions (never a deadline).

    The clock starts at durable server admission (`clock_origin`), not at the
    browser's click. `end_to_end_seconds` is admission to completion (or to now
    while active); `slo_objective_seconds` is the per-plan objective (240 s,
    owner decision 2026-10-04); `slo_exceeded` compares the two and is null
    when the intervals are not known (`timing_issues` names why). Extra keys a
    later engine adds pass through.
    """

    model_config = ConfigDict(extra="allow")
    machine_generation_complete: Optional[bool] = None
    four_language_completion_seconds: Optional[float] = None
    four_language_slo_met: Optional[bool] = None
    contract_version: str
    clock_origin: Literal["durable_server_admission"]
    observed_at: Optional[str]
    admitted_at: Optional[str]
    first_dispatch_at: Optional[str]
    current_attempt_started_at: Optional[str]
    current_attempt_run_seconds: Optional[float]
    current_attempt_elapsed_seconds: Optional[float]
    queue_seconds: Optional[float]
    # Holds after the first dispatch (waits for the AI service or a source
    # permission) are generation time, never queue (staging bbc6df55).
    wait_seconds: Optional[float] = None
    generation_seconds: Optional[float] = None
    run_seconds: Optional[float]
    end_to_end_seconds: Optional[float]
    episode_started_at: Optional[str]
    episode_first_dispatch_at: Optional[str]
    episode_queue_seconds: Optional[float]
    episode_wait_seconds: Optional[float] = None
    episode_run_seconds: Optional[float]
    episode_elapsed_seconds: Optional[float]
    slo_objective_seconds: float
    slo_exceeded: Optional[bool]
    episode_slo_exceeded: Optional[bool]
    # Met only by a complete four-language plan (outcome completed_four_language) within the objective.
    objective_met: Optional[bool] = None
    outcome: Optional[str] = None
    intervals_known: bool
    timing_issues: list[str]
