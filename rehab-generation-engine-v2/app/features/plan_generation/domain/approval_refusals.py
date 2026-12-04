"""Why a review decision was refused: one stable machine code per precondition.

Every approve, reject, edit and approve-and-activate refusal answers HTTP 409
with the outer code ``JOB_NOT_APPROVABLE`` (kept for clients that know only
it) and, since v2-api-contract gap 2, a ``reason`` naming the exact
precondition that refused it. The envelope (api/exception_handlers.py):

    {"code": "JOB_NOT_APPROVABLE", "reason": "<REASON>", "message": "<REASON>",
     "details": {...}}

``message`` is the reason code itself, never prose: the web client localizes
the reason in en, ru, uz and uz-Cyrl. ``details`` carries only machine values
(claim paths, finding ids, revision numbers, job status, codes), never the
plan's clinical text. The English sentence a raise site writes stays on the
exception for server logs and is not sent.

This module is the one place the set is defined. A raise site names its reason
as ``ApprovalRefusal.X``; tests/features/plan_generation/api/
test_every_approval_refusal_names_its_reason.py proves every raise in app/
names one and drives every reason through its branch.
"""

from __future__ import annotations

from enum import Enum


class ApprovalRefusal(str, Enum):
    # -- the job's state ------------------------------------------------------
    WRONG_STATE = "WRONG_STATE"  # details.status: the job is not awaiting this decision
    ALREADY_APPROVED = "ALREADY_APPROVED"  # status approving/approved
    PLAN_REJECTED = "PLAN_REJECTED"  # status rejected
    NO_GENERATED_PLAN = "NO_GENERATED_PLAN"  # succeeded with no stored result
    EPISODE_NOT_CURRENT = "EPISODE_NOT_CURRENT"  # superseded or closed generation episode
    # -- the reviewed revision -------------------------------------------------
    REVIEWED_REVISION_REQUIRED = "REVIEWED_REVISION_REQUIRED"  # no expected_edit_count sent
    STALE_REVISION = "STALE_REVISION"  # details.current_revision / reviewed_revision
    APPROVAL_CLAIM_REFUSED = "APPROVAL_CLAIM_REFUSED"  # the guarded claim lost a race
    APPROVAL_CLAIM_LOST = "APPROVAL_CLAIM_LOST"  # the claim vanished before the plan was recorded
    # -- the plan's content ----------------------------------------------------
    PLAN_INCOMPLETE = "PLAN_INCOMPLETE"  # details.paths: verification removed required structure
    DRAFT_HAS_NO_PLAN = "DRAFT_HAS_NO_PLAN"  # abstaining draft without phases; details.verdict
    NO_EXERCISE = "NO_EXERCISE"  # no exercise in any phase
    REQUIRED_SECTION_BLANK = "REQUIRED_SECTION_BLANK"  # details.paths
    PRESENTATION_NOT_READY = "PRESENTATION_NOT_READY"
    PRESENTATION_TEXT_HELD = "PRESENTATION_TEXT_HELD"  # details.language, details.paths: sentences the verifier did not confirm (decision 2)
    MASTER_EDIT_REQUIRED = "MASTER_EDIT_REQUIRED"
    STALE_MASTER_REVISION = "STALE_MASTER_REVISION"
    # -- a review record the doctor has not made ----------------------------------
    TIMELINE_UNCONFIRMED = "TIMELINE_UNCONFIRMED"  # details.paths
    EXERCISE_DRAFT_UNCONFIRMED = "EXERCISE_DRAFT_UNCONFIRMED"  # details.paths
    DISCLOSURE_UNCONFIRMED = "DISCLOSURE_UNCONFIRMED"  # details.paths
    SOURCE_PREPARATION_UNREVIEWED = "SOURCE_PREPARATION_UNREVIEWED"  # details.codes
    SELF_CHECK_UNREVIEWED = "SELF_CHECK_UNREVIEWED"  # details.violations (codes)
    ACUTE_REVIEW_UNDECIDED = "ACUTE_REVIEW_UNDECIDED"
    # The post-job watchdog (application/watchdog.py) found a BLOCK invariant in
    # this job's persisted records; details.codes names the checks (W-xx). An
    # operator reads the watchdog_audit event; nothing the doctor does clears it.
    WATCHDOG_BLOCK = "WATCHDOG_BLOCK"  # details.codes
    # -- the doctor's finding dispositions -----------------------------------------
    FINDING_DISPOSITION_MISSING = "FINDING_DISPOSITION_MISSING"  # details.finding_ids
    FINDING_STOPPED = "FINDING_STOPPED"  # details.finding_ids marked Stop
    FINDING_DISPOSITION_UNKNOWN_FINDING = "FINDING_DISPOSITION_UNKNOWN_FINDING"  # details.finding_ids
    FINDING_DISPOSITION_DUPLICATE = "FINDING_DISPOSITION_DUPLICATE"  # details.finding_ids
    FINDING_DISPOSITION_INVALID = "FINDING_DISPOSITION_INVALID"  # details.finding_ids
    # A disposition named a finding whose subject an edit changed, and the finding
    # now in its place has none (details.finding_ids: the findings to decide again).
    FINDING_DISPOSITION_INVALIDATED = "FINDING_DISPOSITION_INVALIDATED"
    # -- the doctor's edit -------------------------------------------------------
    EDIT_SCHEMA_INVALID = "EDIT_SCHEMA_INVALID"  # details.loc / details.type (pydantic)
    DOCTOR_PLAN_INCOMPLETE = "DOCTOR_PLAN_INCOMPLETE"  # a doctor-written draft body; details.loc/type
    DOSE_TIME_INVALID = "DOSE_TIME_INVALID"  # details.paths
    # A medicine's changed schedule the doctor has not confirmed as reconciled
    # with its wording (details.paths: medication_schedule.{i} rows), and one
    # whose structured fields the engine cannot schedule together (details.paths:
    # medication_schedule.{i}.{field}); application/medication_edit_contract.py.
    MEDICATION_TIMING_UNCONFIRMED = "MEDICATION_TIMING_UNCONFIRMED"
    MEDICATION_TIMING_CONTRADICTORY = "MEDICATION_TIMING_CONTRADICTORY"
    VIDEO_NOT_CONFIRMED = "VIDEO_NOT_CONFIRMED"  # a new video URL nobody previewed and confirmed
    ACUTE_REVIEW_NOT_REQUIRED = "ACUTE_REVIEW_NOT_REQUIRED"  # an acute decision for a plan with no acute review
    ACUTE_DECISION_INVALID = "ACUTE_DECISION_INVALID"  # only ACTIVATION_PERMITTED can be recorded
    ACUTE_NOTE_REQUIRED = "ACUTE_NOTE_REQUIRED"  # the permission needs the doctor's note
    REGISTRY_SELECTION_UNAVAILABLE = "REGISTRY_SELECTION_UNAVAILABLE"  # no registry reader configured
    REGISTRY_EXERCISE_NOT_AVAILABLE = "REGISTRY_EXERCISE_NOT_AVAILABLE"  # not an active approved row, or a bad path
    SELECTION_POSITION_MISSING = "SELECTION_POSITION_MISSING"  # details.path no longer in the plan
    SELECTION_POSITION_INVALID = "SELECTION_POSITION_INVALID"  # details.path is not an exercise
    REGISTRY_SELECTION_UNBINDABLE = "REGISTRY_SELECTION_UNBINDABLE"  # the row cannot be bound in the plan's language
    REGISTRY_SELECTION_INVALID_DRAFT = "REGISTRY_SELECTION_INVALID_DRAFT"  # the bound plan fails the plan schema
    # -- media and activation ---------------------------------------------------
    MEDIA_REVIEW_CHANGED = "MEDIA_REVIEW_CHANGED"  # a video's content review changed since the read
    PATIENT_MISMATCH = "PATIENT_MISMATCH"  # the job or written plan is another patient's
    ACTIVATION_DECISION_CONFLICT = "ACTIVATION_DECISION_CONFLICT"  # activated with a different decision
    ACTIVATION_RECEIPT_MISMATCH = "ACTIVATION_RECEIPT_MISMATCH"  # the plan version left its receipt
    ACTIVATION_INCOMPLETE = "ACTIVATION_INCOMPLETE"  # not both approved and activated
    # -- a refusal raised by code outside this catalogue (host tests' fakes) ---------
    UNSPECIFIED = "UNSPECIFIED"


# Media questions never refuse approval (decision RG-5, OM-72, F18, HX L-30,
# ledger/decisions.md): approval_use_case._answer_media_questions closes an
# unanswered one as approved without a video. No reason exists for them.


def state_reason(status: str | None) -> ApprovalRefusal:
    """The reason for a job whose status does not admit the decision."""
    value = str(status or "")
    if value in ("approving", "approved"):
        return ApprovalRefusal.ALREADY_APPROVED
    if value == "rejected":
        return ApprovalRefusal.PLAN_REJECTED
    return ApprovalRefusal.WRONG_STATE


REASONS: tuple[str, ...] = tuple(reason.value for reason in ApprovalRefusal)
