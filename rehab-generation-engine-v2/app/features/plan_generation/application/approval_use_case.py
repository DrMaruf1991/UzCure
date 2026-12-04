"""Approval / delivery use cases (Stage K).

Pure orchestration:

  ApprovePlanUseCase  — validate doctor + job + clinic, copy result_json
                        into rehab_plans tree, mark job approved
  RejectPlanUseCase   — validate, mark job rejected
  EditPlanUseCase     — validate edited result against schema, replace
                        result_json, bump edit_count
  DeliverPlanUseCase  — flip plan to 'delivered', push plan_delivered +
                        drug_interaction_warning (Block-severity) to patient

All raise DomainError; presentation layer maps to HTTP.
"""

from __future__ import annotations

import logging
from copy import deepcopy
from datetime import datetime, timezone

from pydantic import ValidationError

from urllib.parse import urlsplit

from app.features.plan_generation.application.candidate_delivery import is_candidate_result
from app.features.plan_generation.application.claim_provenance_projection import (
    preserve_unchanged_claim_provenance,
)
from app.features.plan_generation.application.candidate_pipeline import (
    derive_timeline,
    DOCTOR_COMPLETABLE_SECTIONS,
)
from app.features.plan_generation.application.ports import (
    JobRepo,
    PlanWriter,
)
from app.features.plan_generation.application.plan_edit_history import record_edit
from app.features.plan_generation.application.review_binding import (
    disclosure_confirmation_bound,
    exercise_subject,
    is_bound,
    plan_subject,
    rebind_reviews,
    timeline_subject,
)
from app.features.plan_generation.application.media_binding import (
    confirmed_media,
    rebind_confirmed_media,
    rebind_positional_metadata,
    validate_video_edits,
)
from app.features.plan_generation.domain import (
    ApprovalDecision,
    ApprovalDecisionKind,
    CriticalAckRequired as CriticalAckRequired,
    DeliveryOutcome,
    DeliveryRequest,
    GeneratedPlan,
    JobNotApprovable,
    JobNotFound,
    PlanApproval,
    PlanEditOutcome,
    PlanNotDeliverable,
    PlanNotFound,
    PlanRejection,
    TenancyViolation,
    Verdict,
)
from app.features.plan_generation.domain.approval_refusals import ApprovalRefusal, state_reason
from app.features.plan_generation.domain.findings import (
    DispositionsIncomplete,
    reconcile_dispositions,
)
from app.features.plan_generation.domain.entities import invalid_dose_times
from app.features.plan_generation.domain.retired_plan_fields import without_retired_plan_fields

logger = logging.getLogger(__name__)


def _result_has_block_ddi(result_json: dict | None) -> bool:
    """True if the generated plan carries a "Block"-severity drug interaction.

    Detection mirrors the legacy /plan-approval path (and SqlPlanWriter
    .block_drug_titles): a per-patient critical condition produced by the
    generator from the patient's actual drugs — never a hardcoded rule.
    """
    if not isinstance(result_json, dict):
        return False
    interactions = result_json.get("drug_interactions")
    if not isinstance(interactions, list):
        interactions = result_json.get("drug_exercise_interaction_matrix")
    if not isinstance(interactions, list):
        return False
    for di in interactions:
        if isinstance(di, dict) and str(di.get("severity", "")).strip().lower() == "block":
            return True
    return False


# The domain's own abstaining set: a verdict added there is refused here too
# (a hand-kept copy would let a new abstaining verdict through approval).
_ABSTAINING_VERDICTS = frozenset(verdict.value for verdict in Verdict if verdict.abstains)


def _result_abstains(result_json: dict | None) -> tuple[bool, str]:
    """True + reason if the generated result is a fail-closed abstention (no plan
    body was produced). Such a result has no phases to deliver and MUST NOT be
    approved — the doctor resolves the abstention_reason first."""
    if not isinstance(result_json, dict):
        return False, ""
    verdict = str(result_json.get("verdict", "")).strip().lower()
    if verdict in _ABSTAINING_VERDICTS:
        return True, str(result_json.get("abstention_reason", "")).strip()
    return False, ""


DOCTOR_AUTHORED_PLAN_KEY = "doctor_authored_plan"


def _record_a_plan_the_doctor_wrote(
    reviewed_result: dict, edited: dict, *, doctor_id: int, revision: int
) -> None:
    """The doctor wrote a plan into an abstaining draft: it is now their plan.

    NEVER-FAIL d34 / DOCTOR-CONFIRMS (owner 2026-10-04). An internal stop is
    delivered as a draft whose body is the plan contract's fail-closed shape:
    an abstaining verdict, no phases (doctor_draft.empty_draft_body). Its promise
    is "complete the plan yourself"; the review screen sends the reviewed result
    back with the doctor's phases and the server's verdict untouched. Stored as
    sent, the row held an abstaining verdict beside phases - a state the plan
    contract itself does not admit (GeneratedPlan._enforce_fail_closed clears the
    phases of an abstaining verdict) - and approval refused it for ever as
    "returned as fail-closed ... generate again": the draft could only be thrown
    away, which is a failed generation by another name.

    A body the doctor gave phases no longer abstains: the verdict becomes
    `caution` (a plan that proceeds with Doctor Attention, never `proceed`), the
    abstention reason is cleared from the body, and the server records who wrote
    it, at which revision, and what the generator had returned - so nothing the
    doctor wrote reads as generated or verified. Every other gate still applies
    (an exercise, the required sections, every finding's disposition). A draft
    the doctor has not given phases stays abstaining and stays refused.
    """
    abstains, reason = _result_abstains(reviewed_result)
    if not abstains or not edited.get("phases"):
        return
    generated_verdict = str(reviewed_result.get("verdict") or "").strip().lower()
    try:
        GeneratedPlan.model_validate({**edited, "verdict": "caution", "abstention_reason": ""})
    except ValidationError as exc:
        raise JobNotApprovable(
            f"The plan you wrote is not complete yet: {exc.errors()[0].get('msg')}",
            reason=ApprovalRefusal.DOCTOR_PLAN_INCOMPLETE,
            details=_validation_details(exc),
        ) from exc
    edited["verdict"] = "caution"
    edited["decision"] = "caution"
    edited["abstention_reason"] = ""
    edited.setdefault("__meta", {})[DOCTOR_AUTHORED_PLAN_KEY] = {
        "doctor_id": doctor_id,
        "revision": revision,
        "at": datetime.now(timezone.utc).isoformat(),
        "generated_verdict": generated_verdict,
        "generated_abstention_reason": reason,
    }


def _validation_details(exc: ValidationError) -> dict:
    """The first schema error as machine values (location and type), never pydantic's English."""
    errors = exc.errors()
    first = errors[0] if errors else {}
    return {
        "loc": [str(part) for part in first.get("loc") or ()],
        "type": str(first.get("type") or ""),
    }


def plan_incomplete_problems(result_json: dict | None) -> list[str]:
    """What a delivered d18 verified remainder still lacks (B2B); [] for any other result."""
    from app.features.plan_generation.application.doctor_draft import PLAN_INCOMPLETE
    from app.features.plan_generation.application.pipeline.plan_body import validate_plan_body

    stored = result_json if isinstance(result_json, dict) else {}
    cause = (((stored.get("__meta") or {}).get("artifact") or {}).get("draft") or {}).get("cause")
    if cause != PLAN_INCOMPLETE:
        return []
    return validate_plan_body({k: v for k, v in stored.items() if k != "__meta"}, doctor_completable=True)


def _has_an_exercise(result_json: dict | None) -> bool:
    """A rehabilitation plan prescribes at least one exercise in some phase (A-CLIN-2)."""
    phases = result_json.get("phases") if isinstance(result_json, dict) else None
    return any(
        isinstance(phase, dict) and any(isinstance(e, dict) for e in (phase.get("exercises") or []))
        for phase in (phases or [])
    )


def _blank(value: object) -> bool:
    """Missing, an empty string, or an empty list or object: not an answer."""
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, dict)):
        return not value
    return value is None


def _blank_required_leaves(result_json: dict, *, doctor_completable: bool = True) -> list[str]:
    """The paths of a result's required content that is still blank.

    A phase's name, goal and exercises and the diagnosis are required of every
    plan a patient receives, whichever pipeline wrote it (OP-4). The start date
    is not (PL-8, decided): an undated plan starts on its approval date
    (`apply_start_date_default`). The doctor-completable sections are required when `doctor_completable`
    (approval passes it for a three-layer result: that pipeline is the one that
    withholds a section for the doctor to write; an incumbent result's empty
    list there means "none").

    A required prose leaf the verifier could not get into the patient's script
    is delivered EMPTY for the doctor to write (P1-T8, WRONG_OUTPUT_SCRIPT), and
    a safety-alert section it withheld is the doctor's to write (DOCTOR_COMPLETABLE_
    SECTIONS). Approving either blank would put an empty field in front of a
    patient. An exercise's amount and structured weekly cadence are required
    too: the same prescription predicates generation uses to name the gaps,
    never defaults or a second reading of the frequency label (R4).
    Paths only: the refusal never repeats the plan's clinical text.
    """
    from app.features.plan_generation.application.pipeline.plan_body import (
        DOCTOR_WRITTEN_PHASE_FIELDS,
        uncadenced_exercise_paths,
        undosed_exercise_paths,
    )

    blank: list[str] = []
    for index, phase in enumerate(result_json.get("phases") or []):
        if not isinstance(phase, dict):
            continue
        for key in DOCTOR_WRITTEN_PHASE_FIELDS:
            if _blank(phase.get(key)):
                blank.append(f"phases.{index}.{key}")
    metadata = result_json.get("plan_metadata")
    if _blank(metadata.get("diagnosis_short") if isinstance(metadata, dict) else None):
        blank.append("plan_metadata.diagnosis_short")
    if doctor_completable:
        for section in sorted(DOCTOR_COMPLETABLE_SECTIONS):
            if _blank(result_json.get(section)):
                blank.append(section)
    blank.extend(undosed_exercise_paths(result_json))
    blank.extend(f"{path}.days_per_week" for path in uncadenced_exercise_paths(result_json))
    return blank


START_DATE_RULE = "approval_date"
# Top-level keys the doctor's read adds (api/routes._clinical_result_view); an
# edit that echoes them back never stores them.
READ_PROJECTION_KEYS = ("start_date_default",)


def start_date_default(result_json: dict | None, *, now: datetime | None = None) -> dict | None:
    """The start date an undated plan will take, for the review screen (PL-8).

    None when the doctor set one (a doctor-set date always wins). Otherwise the
    clinic calendar date of approval: shown before approval, and editable - the
    doctor writes `plan_metadata.start_date` to replace it. The engine never
    infers a start date from the case.
    """
    metadata = (result_json or {}).get("plan_metadata") if isinstance(result_json, dict) else None
    if not isinstance(metadata, dict) or not _blank(metadata.get("start_date")):
        return None
    from app.core.clinic_time import clinic_date_of

    day = clinic_date_of(now or datetime.now(timezone.utc)).isoformat()
    return {"rule": START_DATE_RULE, "date": day, "editable": True}


def apply_start_date_default(result_json: dict, *, doctor_id: int) -> bool:
    """Write the approval date onto an undated plan at approval (PL-8).

    Recorded beside it (`__meta.start_date_default`) so the plan says the date
    was the default, not the doctor's entry. True when it applied.
    """
    default = start_date_default(result_json)
    if default is None:
        return False
    result_json["plan_metadata"]["start_date"] = default["date"]
    meta = result_json.get("__meta")
    if not isinstance(meta, dict):
        meta = {}
        result_json["__meta"] = meta
    meta["start_date_default"] = {
        "rule": START_DATE_RULE,
        "date": default["date"],
        "doctor_id": doctor_id,
    }
    return True


TIMELINE_AWAITING_DOCTOR = "AWAITING_DOCTOR"
TIMELINE_CONFIRMED = "CONFIRMED"
TIMELINE_CONFIRMATION_FLAG = "timeline_confirmed"


def _timeline_inputs(result_json: dict | None) -> list:
    """The authored timeline values an edit can change: weeks and phase spans."""
    body = result_json if isinstance(result_json, dict) else {}
    metadata = body.get("plan_metadata") if isinstance(body.get("plan_metadata"), dict) else {}
    phases = [phase for phase in (body.get("phases") or []) if isinstance(phase, dict)]
    return [
        metadata.get("total_duration_weeks"),
        [(phase.get("duration"), phase.get("duration_days")) for phase in phases],
    ]


def timeline_record(result_json: dict | None) -> dict:
    """The pipeline's signed timeline record (`__meta.artifact.timeline`), or {}."""
    meta = (result_json or {}).get("__meta") if isinstance(result_json, dict) else None
    artifact = meta.get("artifact") if isinstance(meta, dict) else None
    record = artifact.get("timeline") if isinstance(artifact, dict) else None
    return dict(record) if isinstance(record, dict) else {}


def timeline_confirmation(result_json: dict | None) -> dict:
    """The doctor's recorded confirmation (`__meta.timeline_confirmation`), or {}."""
    meta = (result_json or {}).get("__meta") if isinstance(result_json, dict) else None
    record = meta.get("timeline_confirmation") if isinstance(meta, dict) else None
    return dict(record) if isinstance(record, dict) else {}


def timeline_awaiting_doctor(result_json: dict | None) -> list[str]:
    """The timeline paths the doctor must still confirm before approval.

    The pipeline delivers a programme length the verifier did not accept with
    its authored value kept and `__meta.artifact.timeline.state ==
    "AWAITING_DOCTOR"` (never pruned: an unreadable phase length used to fail
    thirteen staging jobs). Approving it unconfirmed would schedule a patient on
    a length nobody stood behind. The doctor confirms through an edit carrying
    `plan_metadata.timeline_confirmed: true`, which the edit use case records
    as `__meta.timeline_confirmation`; the signed artifact record is never
    rewritten.
    """
    record = timeline_record(result_json)
    if str(record.get("state") or "") != TIMELINE_AWAITING_DOCTOR:
        return []
    # P4: the confirmation counts only for the length it confirmed
    # (review_binding.timeline_subject); an edit of the weeks or a phase span
    # since then leaves the length awaiting the doctor again.
    confirmation = timeline_confirmation(result_json)
    if str(confirmation.get("state") or "") == TIMELINE_CONFIRMED and is_bound(
        confirmation, timeline_subject(result_json)
    ):
        return []
    paths = [str(path) for path in (record.get("paths") or []) if str(path)]
    return paths or [str(record.get("claim_path") or "plan_metadata.total_duration_weeks")]


from app.features.plan_generation.application.safety_review import (  # noqa: E402
    ACTIVATION_PERMITTED,
    ACUTE_ACTIVATION_REVIEW,
    ACUTE_REVIEW_FLAG,
    acute_review_awaiting_doctor as acute_review_awaiting_doctor,
    acute_review_decision as acute_review_decision,
    safety_review_record,
)

DISCLOSURE_CONFIRMATION_FLAG = "disclosures_confirmed"
DISCLOSURE_CONFIRMED = "CONFIRMED"


def disclosures_awaiting_doctor(result_json: dict | None) -> list[str]:
    """The required disclosures delivered as the server's own sentence, unconfirmed.

    A disclosure the verifier could not support in the plan's language is
    delivered with the server's statement of the missing fact
    (`__meta.artifact.disclosure_provenance` rows whose `verification` is
    `server_source_sentence`). The doctor confirms them through an edit
    carrying `plan_metadata.disclosures_confirmed: true`, recorded as
    `__meta.disclosure_confirmation`; the signed artifact record is never
    rewritten.
    """
    meta = (result_json or {}).get("__meta") if isinstance(result_json, dict) else None
    pending = _server_sentence_disclosures(result_json)
    if not pending:
        return []
    confirmation = meta.get("disclosure_confirmation") if isinstance(meta, dict) else None
    # P4: the confirmation counts for the sentences it confirmed, as they were.
    if (
        isinstance(confirmation, dict)
        and str(confirmation.get("state") or "") == DISCLOSURE_CONFIRMED
        and set(pending) <= set(map(str, confirmation.get("claim_paths") or []))
        and disclosure_confirmation_bound(result_json, confirmation)
    ):
        return []
    return pending


def _server_sentence_disclosures(result_json: dict | None) -> list[str]:
    """The disclosures delivered as the server's own sentence, confirmed or not."""
    meta = (result_json or {}).get("__meta") if isinstance(result_json, dict) else None
    artifact = meta.get("artifact") if isinstance(meta, dict) else None
    rows = artifact.get("disclosure_provenance") if isinstance(artifact, dict) else None
    return [
        str(row.get("claim_path") or row.get("disclosure_id") or "")
        for row in (rows or [])
        if isinstance(row, dict) and row.get("verification") == "server_source_sentence"
    ]


SOURCE_PREPARATION_REVIEW_FLAG = "source_preparation_reviewed"
SOURCE_PREPARATION_REVIEWED = "REVIEWED"


def source_preparation_notice_codes(result_json: dict | None) -> list[str]:
    """The server's notices that source text was withheld before the model calls.

    A disclosure line on the review screen (owner rule 2026-10-11): the plan
    was prepared without that text. Never an approval blocker.
    """
    meta = (result_json or {}).get("__meta") if isinstance(result_json, dict) else None
    safety = meta.get("safety") if isinstance(meta, dict) else None
    notices = safety.get("source_preparation_notices") if isinstance(safety, dict) else None
    return [
        str(row.get("code"))
        for row in (notices or [])
        if isinstance(row, dict) and row.get("code") == "SOURCE_PREPARATION_REDACTION"
    ]


def source_preparation_awaiting_doctor(result_json: dict | None) -> list[str]:
    """Source text withheld before the model calls, not yet reviewed by the doctor.

    Text after a patient label that might identify the patient is withheld at
    the privacy boundary (app.core.phi_deid) and the plan is prepared without
    it, so the plan cannot appear fully assessed: the server's own notice in
    `__meta.safety.source_preparation_notices` waits until the doctor, who holds
    the original case text, records a review through an edit carrying
    `plan_metadata.source_preparation_reviewed: true`. The record is
    `__meta.source_preparation_review`; the withheld text is never stored.
    """
    meta = (result_json or {}).get("__meta") if isinstance(result_json, dict) else None
    pending = source_preparation_notice_codes(result_json)
    if not pending:
        return []
    review = meta.get("source_preparation_review")
    if isinstance(review, dict) and str(review.get("state") or "") == SOURCE_PREPARATION_REVIEWED:
        return []
    return pending


SELF_CHECK_REVIEW_FLAG = "self_check_reviewed"
SELF_CHECK_REVIEWED = "REVIEWED"


def self_check_awaiting_doctor(result_json: dict | None) -> list[str]:
    """The failed self-check codes of this plan the doctor has not yet reviewed.

    The worker evaluates the plan's self-reports (`__meta.self_check`) on every
    generation and escalates a failure as `plan_self_check_failed` (C6-1). A
    failure is not evidence the clinical content is wrong, so the plan is still
    delivered; but a plan that declares itself non-compliant is not approved
    until the doctor has recorded a review of that declaration, through an edit
    carrying `plan_metadata.self_check_reviewed: true`, recorded as
    `__meta.self_check_review`. The server's own record is never rewritten.
    """
    meta = (result_json or {}).get("__meta") if isinstance(result_json, dict) else None
    check = meta.get("self_check") if isinstance(meta, dict) else None
    if not isinstance(check, dict) or check.get("ok") is not False:
        return []
    codes = [
        str(row.get("code") or "self_check_failed")
        for row in (check.get("violations") or [])
        if isinstance(row, dict)
    ] or ["self_check_failed"]
    review = meta.get("self_check_review")
    if isinstance(review, dict) and str(review.get("state") or "") == SELF_CHECK_REVIEWED:
        return []
    return codes


# What each self-check reports about WHERE it failed, by the check it ran
# (jobs/worker._self_check, `checked`): the language report's field paths and
# the plan's own words it names. Machine values only; the report's English
# `mismatches` strings (the violation's `detail`) are the operator's.
_SELF_CHECK_SUBJECTS = {
    "language_inconsistent": (
        "language",
        ("field_script_mismatches", "field_language_mismatches"),
        ("foreign_prose_words", "mixed_script_words"),
    ),
}


def self_check_projection(meta: dict | None) -> dict | None:
    """The plan's self-check as the doctor reads it (v2-api-contract gap 5).

    `awaiting_doctor` is exactly `self_check_awaiting_doctor`, the list approval
    refuses with (reason SELF_CHECK_UNREVIEWED, details.violations); each
    violation names its code and the fields and words it concerns. None when the
    plan carries no self-check.
    """
    check = meta.get("self_check") if isinstance(meta, dict) else None
    if not isinstance(check, dict):
        return None
    violations = []
    for row in check.get("violations") or []:
        if not isinstance(row, dict):
            continue
        code = str(row.get("code") or "self_check_failed")
        record_key, path_keys, word_keys = _SELF_CHECK_SUBJECTS.get(code, (None, (), ()))
        record = meta.get(record_key) if record_key else None
        record = record if isinstance(record, dict) else {}
        violations.append(
            {
                "code": code,
                "paths": list(dict.fromkeys(str(p) for k in path_keys for p in record.get(k) or [] if str(p))),
                "words": list(dict.fromkeys(str(w) for k in word_keys for w in record.get(k) or [] if str(w))),
            }
        )
    return {
        "ok": check.get("ok") is not False,
        "checked": [str(name) for name in check.get("checked") or []],
        "violations": violations,
        "awaiting_doctor": self_check_awaiting_doctor({"__meta": meta}),
    }


EXERCISE_CONFIRMATION_FLAG = "confirmed_exercises"


def exercise_drafts(result_json: dict | None) -> dict:
    """Signed draft questions projected onto their current exercise identities."""
    meta = (result_json or {}).get("__meta") if isinstance(result_json, dict) else None
    artifact = meta.get("artifact") if isinstance(meta, dict) else None
    record = artifact.get("exercise_drafts") if isinstance(artifact, dict) else None
    if not isinstance(record, dict) or not isinstance(result_json, dict):
        return {}
    identities = _exercise_identity_map(result_json)
    locations = meta.get("exercise_draft_locations") if isinstance(meta, dict) else None
    projected = {}
    for old_path, info in record.items():
        if not isinstance(info, dict):
            continue
        registry_id = str(info.get("registry_id") or "")
        if isinstance(locations, dict):
            matches = [path for path in locations.get(old_path, []) if _exercise_at(result_json, path) is not None]
            matches = [path for path in matches if not identities.get(path) or not registry_id or identities[path] == registry_id]
        else:
            # An immutable draft names an occurrence, not every appearance of
            # that registry exercise across the programme's phases.
            matches = [old_path] if identities.get(old_path) == registry_id and registry_id else []
            if not matches:
                candidates = [path for path, identity in identities.items() if registry_id and identity == registry_id]
                matches = candidates if len(candidates) == 1 else []
        if not isinstance(locations, dict) and not matches and _exercise_at(result_json, old_path) is not None:
            # Unknown identity is not proof the Doctor removed the question.
            # A demonstrably different registry selection resolves the old one.
            if not identities.get(old_path) or not registry_id:
                matches = [old_path]
        for path in matches:
            projected[path] = {**info, "original_path": old_path}
    return projected


def _exercise_identity_map(result_json: dict) -> dict[str, str]:
    # Persistence already resolves the server's identity sidecar after public
    # serialization strips exercise_id. Review must use the same contract.
    from app.features.plan_generation.infrastructure.plan_writer import _build_provenance_resolver

    resolve = _build_provenance_resolver(result_json)
    identities = {}
    for pi, phase in enumerate(result_json.get("phases") or []):
        for ei, exercise in enumerate(phase.get("exercises") or []):
            identities[f"phases.{pi}.exercises.{ei}"] = resolve(
                phase.get("phase_number", pi + 1), ei, exercise
            )
    return identities


def _exercise_id_at(result_json: dict, path: str) -> str:
    return _exercise_identity_map(result_json).get(path, "")


def exercise_drafts_awaiting_doctor(result_json: dict | None) -> list[str]:
    """Draft exercises the doctor has neither confirmed nor removed.

    A registry exercise the verifier could not support is delivered with its
    advisory prose withheld and recorded in `__meta.artifact.exercise_drafts`
    (candidate_pipeline.draftable_exercise_refusals). The doctor confirms it
    through an edit carrying `plan_metadata.confirmed_exercises: [paths]`,
    recorded as `__meta.exercise_confirmations`; removing the exercise (or
    replacing it with another registry row) resolves it too. Approving a plan
    with an unconfirmed draft would send a patient an exercise nobody stood
    behind as written.
    """
    if not isinstance(result_json, dict):
        return []
    drafts = exercise_drafts(result_json)
    if not drafts:
        return []
    meta = result_json.get("__meta") if isinstance(result_json.get("__meta"), dict) else {}
    confirmations = meta.get("exercise_confirmations") if isinstance(meta.get("exercise_confirmations"), dict) else {}
    pending: list[str] = []
    for path in sorted(drafts):
        info = drafts[path] if isinstance(drafts[path], dict) else {}
        present = _exercise_id_at(result_json, path)
        if not present:
            pending.append(path)  # unresolved identity cannot silently clear review
            continue
        if info.get("registry_id") and present != str(info.get("registry_id")):
            continue  # explicitly replaced with another registry selection
        confirmed = confirmations.get(path) if isinstance(confirmations, dict) else None
        # P4: the confirmation counts for the exercise as it was confirmed
        # (identity AND content); a later change of its dose or prose reopens it.
        if (
            isinstance(confirmed, dict)
            and str(confirmed.get("exercise_id") or "") == present
            and is_bound(confirmed, exercise_subject(result_json, path))
        ):
            continue
        pending.append(path)
    return pending


MEDIA_QUESTION_STATE = "DOCTOR_MAY_ADD"
MEDIA_ACCEPTED_REASON = "the doctor accepted this without a video"
# RG-5, OM-72, F18, HX L-30 (decided): a media question never blocks approval.
MEDIA_CLOSED_REASON = (
    "approved without a video: no demonstration was confirmed for this exercise at approval"
)
MEDIA_CLOSED_FLAG = "closed_at_approval_without_video"


def _exercise_at(result_json: dict, path: str) -> dict | None:
    parts = path.split(".")
    if len(parts) != 4 or parts[0] != "phases" or parts[2] != "exercises":
        return None
    try:
        phase_index, exercise_index = int(parts[1]), int(parts[3])
    except ValueError:
        return None
    phases = result_json.get("phases") or []
    if not (0 <= phase_index < len(phases)):
        return None
    exercises = (phases[phase_index] or {}).get("exercises") or []
    if not (0 <= exercise_index < len(exercises)):
        return None
    exercise = exercises[exercise_index]
    return exercise if isinstance(exercise, dict) else None


def _is_video_url(value: str) -> bool:
    """A demonstration address: http(s) with a host. candidate_delivery's
    `_is_media_answer` judges CONFIRMATIONS (a confirmed asset or the
    acceptance token, D-21); here the value is an exercise's video_url and must
    be an address a browser can open (Astra probe)."""
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def open_media_questions(result_json: dict) -> list[str]:
    """Media questions this approval's decision has not answered: no confirmed
    video for the exercise. Shown to the doctor, never a block (RG-5). Only the
    decision answers one (a confirmation, or `media_accepted_without_video`);
    an edit, a display label or a flag stored on an earlier revision never does."""
    meta = result_json.get("__meta") if isinstance(result_json, dict) else None
    safety = meta.get("safety") if isinstance(meta, dict) else None
    open_paths: list[str] = []
    for binding in (safety.get("media_bindings") if isinstance(safety, dict) else None) or []:
        if not isinstance(binding, dict) or str(binding.get("media_state") or "") != MEDIA_QUESTION_STATE:
            continue
        path = str(binding.get("claim_path") or "")
        exercise = _exercise_at(result_json, path)
        if exercise is None:
            continue
        video = str(exercise.get("video_url") or "").strip()
        if video and _is_video_url(video) and confirmed_media(result_json, path, exercise):
            continue
        open_paths.append(path)
    return open_paths


def _answer_media_questions(
    result_json: dict, accepted_paths: set[str]
) -> tuple[list[str], list[str]]:
    """Resolve the server's media questions against the doctor's answers.

    Mutates ``result_json`` in place. Returns (unanswered descriptions, accepted
    paths); the first is always empty since RG-5 and is kept for callers.

    A MEDIA QUESTION NEVER BLOCKS APPROVAL (RG-5, OM-72, F18, HX L-30; decided
    in ledger/decisions.md). Every exercise whose registry video awaited
    content review was a DOCTOR_MAY_ADD question, and approval refused the plan
    until each one was answered (staging milestone: 76/76). Now:

    * a confirmed demonstration (this plan's __meta.confirmed_media, same URL
      and exercise fingerprint) answers it with a video;
    * the doctor's explicit acceptance (`media_accepted_without_video`) is
      recorded as `accepted_without_video`;
    * anything else is CLOSED at approval as approved without a video
      (`closed_at_approval_without_video`, reason recorded) - never an
      acceptance the doctor did not give. A video URL nobody confirmed is
      removed from the exercise first: no unconfirmed video reaches a patient.

    A path the doctor accepted that nobody asked about is ignored: it answers
    no question.
    """
    meta = result_json.get("__meta")
    safety = meta.get("safety") if isinstance(meta, dict) else None
    bindings = safety.get("media_bindings") if isinstance(safety, dict) else None
    accepted: list[str] = []
    for binding in bindings or []:
        if not isinstance(binding, dict):
            continue
        if str(binding.get("media_state") or "") != MEDIA_QUESTION_STATE:
            continue
        path = str(binding.get("claim_path") or "")
        exercise = _exercise_at(result_json, path)
        if exercise is None:
            # The exercise is no longer in the plan (deleted by the doctor).
            # The binding is closed HERE, in the plan that will be written, so
            # delivery - which asks about every open binding - does not refuse
            # a plan approval accepted (Astra probe 2026-09-05).
            binding["media_state"] = "NOT_REQUIRED"
            binding["reason"] = "the exercise was removed by the reviewing doctor"
            continue
        video = str(exercise.get("video_url") or "").strip()
        if video and _is_video_url(video) and confirmed_media(result_json, path, exercise):
            continue  # answered with a confirmed video
        if video:
            # Not a demonstration anyone confirmed for this exercise: it never
            # reaches the patient, and it does not hold the plan back.
            exercise.update(video_url="", has_video=False)
            exercise.pop("video_source", None)
            exercise.pop("media_asset_id", None)
        exercise["media_state"] = "unavailable"
        # The server binding is authoritative. A plain clinical edit cannot
        # answer this question by changing the public display-state field.
        if path in accepted_paths:
            binding["accepted_without_video"] = True
            binding["reason"] = MEDIA_ACCEPTED_REASON
            accepted.append(path)
            continue
        binding[MEDIA_CLOSED_FLAG] = True
        binding["reason"] = MEDIA_CLOSED_REASON
    return [], accepted


# The job record's episode_status is the EFFECTIVE status (job_repo
# _episode_status_projection): `open` while the episode still answers the
# patient's question, including after a newer submission that produced nothing.
_EPISODE_NOT_CURRENT = (
    "This generation episode is closed or superseded. "
    "Open the current episode and review its plan before approval."
)


class ApprovePlanUseCase:
    def __init__(self, job_repo: JobRepo, plan_writer: PlanWriter):
        self._jobs = job_repo
        self._writer = plan_writer

    async def execute(self, decision: ApprovalDecision) -> PlanApproval:
        if decision.kind is not ApprovalDecisionKind.APPROVE:
            raise ValueError("ApprovePlanUseCase requires kind=APPROVE")

        job = await self._jobs.get(
            job_id=decision.job_id,
            doctor_id=decision.doctor_id,
            clinic_id=decision.clinic_id,
        )
        if job is None:
            raise JobNotFound(f"Job {decision.job_id} not found")
        from .generation_strategy import (
            DEFAULT_STRATEGY, StrategyNotAuthorized, allowed_experiment_patients, resolve_strategy,
        )
        strategy = getattr(job, "generation_strategy", None)
        if strategy not in (None, DEFAULT_STRATEGY):
            # The durable job, not editable result metadata, owns its strategy
            # and patient. Recheck the current grant before any approval claim
            # or patient-facing write (including approve-and-activate).
            from app.core.deployment_class import deployment_class
            from app.features.plan_generation.settings import get_plan_v2_settings

            try:
                resolve_strategy(strategy, patient_id=job.patient_id, deployment=deployment_class(),
                    allowed_patients=allowed_experiment_patients(
                        get_plan_v2_settings().PLAN_GENERATION_EXPERIMENT_PATIENT_IDS))
            except StrategyNotAuthorized as refused:
                raise TenancyViolation("The experiment is not authorized for this job's patient on this deployment.") from refused
        # EVERY GATE, IN ITS ORDER, FROM ONE FUNCTION (audit F01 / P24).
        # approval_readiness.approval_blockers evaluates the job state, the
        # episode, the reviewed revision, the required content, every pending
        # review record, the acute review, the critical acknowledgement and the
        # finding dispositions - the checks this method raised one by one - and
        # the job read publishes the same list as `review.readiness`, so the
        # screen and this gate cannot disagree. Checked BEFORE anything is
        # persisted: a refusal leaves the job exactly as it was, and the
        # doctor's retry quotes the same revision.
        from app.features.plan_generation.application.approval_readiness import (
            approval_blockers,
            raise_first,
        )

        raise_first(
            approval_blockers(
                status=job.status,
                result=job.result,
                episode_status=getattr(job, "episode_status", None),
                current_revision=int(getattr(job, "edit_count", 0) or 0),
                expected_edit_count=decision.expected_edit_count,
                expected_master_revision=decision.expected_master_revision,
                require_master_revision=True,
                critical_safety_acknowledged=bool(decision.critical_safety_acknowledged),
                finding_dispositions=decision.finding_dispositions,
            )
        )

        # -- Every media question the server asked is resolved, never a block --
        # A DOCTOR_MAY_ADD exercise is a question: confirm a demonstration, or
        # accept it without one; unanswered, it is closed as approved without
        # a video (RG-5). Resolved in memory here; persisted only after the
        # claim succeeds.
        from app.features.plan_generation.application.media_binding import project_media_authority
        review_media = getattr(self._writer, "review_media_authority", None)
        result_json = await review_media(job.result) if callable(review_media) else project_media_authority(job.result)
        # A result stored before the four sections were retired (2026-10-01)
        # is approved, recorded and written without them: the doctor reviewed
        # it without them, and nothing downstream may write them.
        result_json = without_retired_plan_fields(result_json)
        # Every safety finding has a disposition, none of them Stop, before
        # the claim; the record travels with the approved plan (__meta).
        try:
            dispositions = reconcile_dispositions(result_json, list(decision.finding_dispositions))
        except DispositionsIncomplete as exc:
            raise JobNotApprovable(
                str(exc), reason=exc.reason, details={"finding_ids": exc.finding_ids}
            ) from exc
        if dispositions:
            meta = dict(result_json.get("__meta") or {})
            meta["finding_dispositions"] = dispositions
            result_json["__meta"] = meta
        # A media question never blocks approval (RG-5): an unanswered one is
        # closed here as approved without a video, and recorded as such.
        _, accepted = _answer_media_questions(
            result_json, set(decision.media_accepted_without_video)
        )
        # PL-8: an undated plan starts on its approval date, recorded as the
        # default (never inferred from the case; a doctor-set date wins).
        start_dated = apply_start_date_default(result_json, doctor_id=decision.doctor_id)
        closed_media = [
            binding
            for binding in ((result_json.get("__meta") or {}).get("safety") or {}).get(
                "media_bindings"
            )
            or []
            if isinstance(binding, dict) and binding.get(MEDIA_CLOSED_FLAG) is True
        ]

        # Atomically claim the job before writing. The status check above is a
        # fast-fail; this guarded UPDATE is the real concurrency gate. Without
        # it two simultaneous approvals both pass the check and each runs
        # write_approved_plan, leaving the patient with two is_current_version
        # plans plus duplicate daily_tasks / medication_schedules. Only the
        # caller that flips succeeded -> approving proceeds.
        claimed = await self._jobs.claim_for_approval(
            job_id=decision.job_id,
            doctor_id=decision.doctor_id,
            clinic_id=decision.clinic_id,
            expected_edit_count=decision.expected_edit_count,
        )
        if not claimed:
            raise JobNotApprovable(
                "Job is already being approved, was edited after you reviewed it, or is "
                "no longer in 'succeeded' state. Reload and review the current plan.",
                reason=ApprovalRefusal.APPROVAL_CLAIM_REFUSED,
            )

        try:
            write = await self._writer.write_approved_plan(
                job_id=decision.job_id,
                doctor_id=decision.doctor_id,
                clinic_id=decision.clinic_id,
                result_json=result_json,
                approved_by_id=decision.doctor_id,
            )
        except Exception:
            # Release the claim so the doctor can retry rather than being stuck
            # in the transient 'approving' state.
            await self._jobs.release_approval_claim(
                job_id=decision.job_id,
                doctor_id=decision.doctor_id,
                clinic_id=decision.clinic_id,
            )
            raise

        if accepted or dispositions or closed_media or start_dated:
            # The plan the patient gets already carries the media acceptance
            # and per-finding decisions (it was
            # written from `result_json` above). The job's own copy is brought
            # into line AFTER the write succeeded: a failed write releases the
            # claim and leaves the revision the doctor's retry will quote
            # untouched (Astra probe: revision 2->3 on a writer failure made
            # the retry stale).
            await self._jobs.update_result(
                job_id=decision.job_id,
                doctor_id=decision.doctor_id,
                clinic_id=decision.clinic_id,
                result=result_json,
                # The record OF the review, not a change TO the reviewed plan.
                # Counting it moved the revision the activation receipt was
                # about to report, so every honest approval looked like a plan
                # edited after the doctor read it (job 993cb5ea, 2026-09-07).
                counts_as_edit=False,
            )
        await self._jobs.mark_approved(
            job_id=decision.job_id,
            doctor_id=decision.doctor_id,
            clinic_id=decision.clinic_id,
            plan_id=write.plan_id,
        )
        approved_at = datetime.now(timezone.utc)
        logger.info(
            "[STAGE_K] approve job=%s plan=%s patient=%s phases=%d exercises=%d meds=%d daily=%d",
            decision.job_id,
            write.plan_id,
            write.patient_id,
            write.phase_count,
            write.exercise_count,
            write.medication_count,
            write.daily_task_count,
        )
        return PlanApproval(
            job_id=decision.job_id,
            plan_id=write.plan_id,
            patient_id=write.patient_id,
            status="approved",
            approved_at=approved_at,
            approved_by_id=decision.doctor_id,
            # getattr, not attribute access: PlanWriter is a Protocol, and this
            # value exists purely to make the persistence hop observable. A writer
            # that does not supply it must not be able to fail an APPROVE -- the
            # plan reaching the doctor outranks the telemetry describing it.
            output_language=str(getattr(write, "output_language", "") or ""),
        )


class RejectPlanUseCase:
    def __init__(self, job_repo: JobRepo):
        self._jobs = job_repo

    async def execute(self, decision: ApprovalDecision) -> PlanRejection:
        if decision.kind is not ApprovalDecisionKind.REJECT:
            raise ValueError("RejectPlanUseCase requires kind=REJECT")

        job = await self._jobs.get(
            job_id=decision.job_id,
            doctor_id=decision.doctor_id,
            clinic_id=decision.clinic_id,
        )
        if job is None:
            raise JobNotFound(f"Job {decision.job_id} not found")
        if job.status not in {"succeeded", "running"}:
            raise JobNotApprovable(
                f"Job is in '{job.status}' state — cannot reject",
                reason=state_reason(job.status),
                details={"status": str(job.status)},
            )

        await self._jobs.mark_rejected(
            job_id=decision.job_id,
            doctor_id=decision.doctor_id,
            clinic_id=decision.clinic_id,
            rejection_reason=decision.note,
        )
        return PlanRejection(
            job_id=decision.job_id,
            status="rejected",
            rejected_at=datetime.now(timezone.utc),
            rejection_reason=decision.note,
        )


def _acute_permission(reviewed_result: dict, acute_decision, *, decision: ApprovalDecision, revision: int) -> dict:
    """The doctor's activation permission as the server records it, or a named refusal."""
    if safety_review_record(reviewed_result).get("state") != ACUTE_ACTIVATION_REVIEW:
        raise JobNotApprovable(
            "This plan has no acute review to decide.",
            reason=ApprovalRefusal.ACUTE_REVIEW_NOT_REQUIRED,
        )
    if not isinstance(acute_decision, dict) or (
        str(acute_decision.get("decision") or "") != ACTIVATION_PERMITTED
    ):
        raise JobNotApprovable(
            "The only acute review decision that can be recorded is that activation is permitted.",
            reason=ApprovalRefusal.ACUTE_DECISION_INVALID,
        )
    note = str(acute_decision.get("note") or "").strip()
    if not note:
        raise JobNotApprovable(
            "Write a note saying how the acute concern was assessed before permitting activation.",
            reason=ApprovalRefusal.ACUTE_NOTE_REQUIRED,
        )
    return {
        "decision": ACTIVATION_PERMITTED,
        "note": note[:2000],
        "revision": revision,
        "doctor_id": decision.doctor_id,
        "doctor_name": decision.doctor_name,
        "at": datetime.now(timezone.utc).isoformat(),
        "concerns": [
            str(row.get("rule_id") or "")
            for row in safety_review_record(reviewed_result).get("concerns") or []
            if isinstance(row, dict)
        ],
    }


class EditPlanUseCase:
    def __init__(self, job_repo: JobRepo, registry_lookup=None, media_review_lookup=None):
        self._jobs = job_repo
        self._registry_lookup = registry_lookup
        self._media_review_lookup = media_review_lookup

    async def execute(self, decision: ApprovalDecision) -> PlanEditOutcome:
        if decision.kind is not ApprovalDecisionKind.EDIT:
            raise ValueError("EditPlanUseCase requires kind=EDIT")
        if decision.edited_result is None:
            raise ValueError("Edit decision missing edited_result payload")

        job = await self._jobs.get(
            job_id=decision.job_id,
            doctor_id=decision.doctor_id,
            clinic_id=decision.clinic_id,
        )
        if job is None:
            raise JobNotFound(f"Job {decision.job_id} not found")
        if job.status != "succeeded":
            raise JobNotApprovable(
                f"Job is in '{job.status}' state — cannot edit",
                reason=state_reason(job.status),
                details={"status": str(job.status)},
            )
        # A plan whose episode no longer answers the patient's question can
        # never be approved (the approval gate below), so revising it is work
        # for nothing and a second competing draft (register E4-6). The same
        # effective status the approval reads (C7-1).
        _episode_status = getattr(job, "episode_status", None)
        if _episode_status is not None and _episode_status != "open":
            raise JobNotApprovable(
                _EPISODE_NOT_CURRENT,
                reason=ApprovalRefusal.EPISODE_NOT_CURRENT,
                details={"episode_status": str(_episode_status)},
            )
        # Edit the same authority projection the Doctor reviewed. Otherwise an
        # unrelated save would restore the old BOUND flag from stored metadata.
        from app.features.plan_generation.application.media_binding import project_media_authority
        reviewed_result = await self._media_review_lookup(job.result or {}) if self._media_review_lookup else project_media_authority(job.result or {})
        reviewed_result = without_retired_plan_fields(reviewed_result)

        from .presentation_authority import (
            active_contract, validate_master_edit, master_body, refresh_master_after_edit,
        )
        validate_master_edit(reviewed_result, edited_language=decision.edited_language,
            expected_master_revision=decision.expected_master_revision)
        # A DOCTOR EDITS IN THE LANGUAGE THEY READ (requirement 1). An edit saved
        # from a current presentation becomes an edit of the English master:
        # language-neutral values as saved, unchanged sentences back to the exact
        # English they were verified against, and the sentences the doctor wrote
        # kept verbatim as the master's pending localized edit (localized_edit.py).
        # Everything below then works on the English master as before.
        localized = None
        if active_contract(reviewed_result) is not None and decision.edited_language != "en":
            from .localized_edit import LocalizedEditRefused, edited_view_to_master

            try:
                body, pending, saved, mapped = edited_view_to_master(
                    reviewed_result, decision.edited_result, str(decision.edited_language))
            except LocalizedEditRefused as refused:
                raise JobNotApprovable(
                    "The plan view you edited is not current.", reason=ApprovalRefusal.PRESENTATION_NOT_READY,
                    details={"language": refused.language, "state": refused.state},
                ) from None
            decision = decision.model_copy(update={"edited_result": body})
            localized = {"language": str(decision.edited_language), "pending": pending,
                         "saved": saved, "mapped": mapped}
        reviewed_result = master_body(reviewed_result)

        # Revision-bound: an edit made against a revision that has since moved
        # on is refused with the two numbers, never merged over the newer plan.
        current_revision = int(getattr(job, "edit_count", 0) or 0)
        if (
            decision.expected_edit_count is not None
            and current_revision != decision.expected_edit_count
        ):
            raise JobNotApprovable(
                "This plan was edited after you opened it (revision "
                f"{current_revision}, you edited revision "
                f"{decision.expected_edit_count}). Reload and repeat your change on the current plan.",
                reason=ApprovalRefusal.STALE_REVISION,
                details={
                    "current_revision": current_revision,
                    "reviewed_revision": decision.expected_edit_count,
                },
            )

        try:
            GeneratedPlan.model_validate(decision.edited_result)
        except ValidationError as exc:
            raise JobNotApprovable(
                f"Edited plan failed schema validation: {exc.errors()[0].get('msg')}",
                reason=ApprovalRefusal.EDIT_SCHEMA_INVALID,
                details=_validation_details(exc),
            ) from exc
        # A dose time is a clock the reminder schedule fires at. One that is not
        # an HH:MM clock is refused by path here, where the doctor can correct
        # it; accepted, it reached the schedule writer, which then withheld the
        # whole medicine's clock schedule as unconfigured (C8-9).
        bad_times = invalid_dose_times(decision.edited_result)
        if bad_times:
            raise JobNotApprovable(
                "DOSE_TIME_INVALID: dose times must be 24-hour HH:MM clock times; correct "
                + ", ".join(bad_times),
                reason=ApprovalRefusal.DOSE_TIME_INVALID,
                details={"paths": list(bad_times)},
            )
        # ONE SCHEDULE PER MEDICINE: THE STRUCTURED FIELDS (ASTRA-02, R4-01).
        # A changed medicine schedule is saved only as the doctor reconciled
        # it; a label is never read to decide that (medication_edit_contract).
        from .medication_edit_contract import (
            record_medication_timing_confirmations,
            require_reconciled_medication_timing,
        )

        changed_medicines = require_reconciled_medication_timing(reviewed_result, decision.edited_result)

        # `__meta` IS THE SERVER'S RECORD, NOT PLAN CONTENT A DOCTOR EDITS.
        #
        # `update_result` replaces the whole row, and the client sends back the
        # object it was rendering — so `__meta` was whatever the caller chose to
        # return. Three things live in there that nothing else can rebuild: the
        # exercise provenance sidecar the plan writer uses to bind each exercise
        # to its registry id and video (an entry that goes missing persists as
        # an invented exercise with no media), the three-layer pipeline identity
        # that decides whether the candidate delivery gate applies at all, and
        # the artifact signature and media bindings that gate names. The read
        # projection also strips operator-only telemetry (`model`, `provider`,
        # token counts, cost) before the screen ever sees it, so a faithful
        # client round trip DESTROYED that telemetry on the first edit.
        #
        # The doctor's authority is over the clinical content, which is every
        # other key and is taken exactly as sent. This restores only the block
        # the server wrote about how the plan was made.
        edited = without_retired_plan_fields(deepcopy(decision.edited_result))
        # Read projections the server computes on every read (PL-8 default)
        # are not plan content: a client round trip never stores them.
        for key in READ_PROJECTION_KEYS:
            edited.pop(key, None)
        from app.features.plan_generation.application.alert_severity import strip_alert_severity

        edited = strip_alert_severity(edited)
        # Source excerpts and their authority describe the recorded input,
        # not editable treatment recommendations. A client cannot rewrite a
        # quotation or promote an extraction to an accepted clinical record.
        # Corrections belong in the attributed Patient360 intake workflow.
        if "case_facts" in reviewed_result:
            edited["case_facts"] = deepcopy(reviewed_result["case_facts"])
        else:
            edited.pop("case_facts", None)
        # The server's verification findings are its record, like `__meta`
        # (plan_edit_history.SERVER_OWNED_KEYS): an edit that omitted them
        # deleted them with no history entry, including ACUTE_SIGNAL_PRESENT
        # rows approval requires a decision on (C7-2, staging 561aa188:
        # 6 rows to 0). The doctor answers a finding with a disposition
        # ("amended" when the edit resolves it), never by removing it.
        if "findings" in reviewed_result:
            edited["findings"] = deepcopy(reviewed_result["findings"])
        else:
            edited.pop("findings", None)
        try:
            validate_video_edits(reviewed_result, edited)
        except ValueError as exc:
            raise JobNotApprovable(str(exc), reason=ApprovalRefusal.VIDEO_NOT_CONFIRMED) from exc
        stored_meta = reviewed_result.get("__meta")
        if isinstance(stored_meta, dict):
            edited["__meta"] = deepcopy(stored_meta)
        else:
            edited.pop("__meta", None)
        record_medication_timing_confirmations(
            edited, changed_medicines, doctor_id=decision.doctor_id, revision=current_revision + 1
        )
        _record_a_plan_the_doctor_wrote(
            reviewed_result, edited, doctor_id=decision.doctor_id, revision=current_revision + 1
        )
        # THE DOCTOR CONFIRMS THE TIMELINE; THE SERVER KEEPS THE DAYS RIGHT.
        # `plan_metadata.timeline_confirmed: true` in the edited body is the
        # doctor's acknowledgement of the programme length (as sent, or as
        # edited in the same request). It is recorded in
        # `__meta.timeline_confirmation` with the revision and the doctor,
        # never inside the signed artifact record. The flag itself is not
        # plan content and is not stored. Every edit re-derives the day
        # counts from the weeks, so an edited length never leaves stale days.
        metadata = edited.get("plan_metadata")
        confirmed = bool(metadata.pop(TIMELINE_CONFIRMATION_FLAG, False)) if isinstance(metadata, dict) else False
        # THE DOCTOR CONFIRMS EACH DRAFT EXERCISE BY PATH. The flag is
        # consumed, not stored; the record names the exercise the doctor saw.
        confirmed_exercises = (
            metadata.pop(EXERCISE_CONFIRMATION_FLAG, None) if isinstance(metadata, dict) else None
        )
        # THE DOCTOR CONFIRMS THE SERVER'S DISCLOSURE SENTENCES. Same shape as
        # the timeline: the flag is consumed, the record names revision and
        # doctor, the signed artifact is untouched.
        disclosures_confirmed = (
            bool(metadata.pop(DISCLOSURE_CONFIRMATION_FLAG, False))
            if isinstance(metadata, dict)
            else False
        )
        # THE DOCTOR REVIEWS WITHHELD SOURCE TEXT. Same shape: the flag is
        # consumed, the record names revision and doctor, nothing withheld is
        # stored.
        source_preparation_reviewed = (
            bool(metadata.pop(SOURCE_PREPARATION_REVIEW_FLAG, False))
            if isinstance(metadata, dict)
            else False
        )
        # THE DOCTOR REVIEWS A FAILED SELF-CHECK. Same shape: the flag is
        # consumed, the record names revision, doctor and the reviewed codes.
        self_check_reviewed = (
            bool(metadata.pop(SELF_CHECK_REVIEW_FLAG, False))
            if isinstance(metadata, dict)
            else False
        )
        # THE DOCTOR'S ACUTE REVIEW DECISION. Same shape as the confirmations:
        # the flag is consumed, never stored as plan content; the record names
        # the decision, the doctor, the revision and the doctor's own note, and
        # the signed warning in `__meta.artifact.safety_review` is untouched.
        acute_decision = (
            metadata.pop(ACUTE_REVIEW_FLAG, None) if isinstance(metadata, dict) else None
        )
        # Recorded once the revision's content is final (below): the
        # permission is bound to the plan it permits (review_binding, P4).
        fresh: dict = {"timeline": False, "acute": False, "disclosure": False, "exercises": set(), "replaced_exercises": {}}
        if disclosures_confirmed and _server_sentence_disclosures(reviewed_result):
            edited.setdefault("__meta", {})["disclosure_confirmation"] = {
                "state": DISCLOSURE_CONFIRMED,
                "revision": current_revision + 1,
                "doctor_id": decision.doctor_id,
                "at": datetime.now(timezone.utc).isoformat(),
                "claim_paths": _server_sentence_disclosures(reviewed_result),
            }
            fresh["disclosure"] = True
        if source_preparation_reviewed and source_preparation_awaiting_doctor(reviewed_result):
            edited.setdefault("__meta", {})["source_preparation_review"] = {
                "state": SOURCE_PREPARATION_REVIEWED,
                "revision": current_revision + 1,
                "doctor_id": decision.doctor_id,
                "at": datetime.now(timezone.utc).isoformat(),
            }
        if self_check_reviewed and self_check_awaiting_doctor(reviewed_result):
            edited.setdefault("__meta", {})["self_check_review"] = {
                "state": SELF_CHECK_REVIEWED,
                "revision": current_revision + 1,
                "doctor_id": decision.doctor_id,
                "at": datetime.now(timezone.utc).isoformat(),
                "violations": self_check_awaiting_doctor(reviewed_result),
            }
        # Bind identity before recording confirmations, including a public
        # idless edit that deletes/reorders another exercise in the same save.
        previous_drafts = exercise_drafts(reviewed_result)
        positions, ambiguous = rebind_positional_metadata(reviewed_result, edited)
        prior_confirmations = (edited.get("__meta") or {}).get("exercise_confirmations")
        if isinstance(prior_confirmations, dict):
            edited["__meta"]["exercise_confirmations"] = {
                positions[path]: record for path, record in prior_confirmations.items() if path in positions
            }
        if previous_drafts:
            locations = {}
            for path, draft in previous_drafts.items():
                original_path = draft.get("original_path", path)
                targets = [positions[path]] if path in positions else ambiguous.get(path, [])
                locations.setdefault(original_path, []).extend(targets)
            edited.setdefault("__meta", {})["exercise_draft_locations"] = {
                path: sorted(set(targets)) for path, targets in locations.items()
            }
        if isinstance(confirmed_exercises, list) and confirmed_exercises:
            record = edited.setdefault("__meta", {}).setdefault("exercise_confirmations", {})
            if not isinstance(record, dict):
                record = {}
                edited["__meta"]["exercise_confirmations"] = record
            for path in confirmed_exercises:
                path = str(path)
                exercise_id = _exercise_id_at(edited, path)
                if not exercise_id:
                    continue
                if isinstance(record.get(path), dict):
                    fresh["replaced_exercises"][path] = record[path]
                record[path] = {
                    "exercise_id": exercise_id,
                    "revision": current_revision + 1,
                    "doctor_id": decision.doctor_id,
                    "at": datetime.now(timezone.utc).isoformat(),
                }
                fresh["exercises"].add(path)
        # Only an edit that touches the timeline (or confirms it) re-derives
        # the days: the server's own arithmetic must never appear in the
        # doctor's attributed history as a change the doctor did not make.
        if is_candidate_result(edited) and (
            confirmed or _timeline_inputs(edited) != _timeline_inputs(reviewed_result)
        ):
            derived, record = derive_timeline(edited)
            for key in ("plan_metadata", "phases"):
                if key in derived:
                    edited[key] = derived[key]
            if confirmed:
                edited.setdefault("__meta", {})["timeline_confirmation"] = {
                    "state": TIMELINE_CONFIRMED,
                    "revision": current_revision + 1,
                    "doctor_id": decision.doctor_id,
                    "at": datetime.now(timezone.utc).isoformat(),
                    "claim_path": record.get("claim_path"),
                    "values": {
                        "plan_metadata.total_duration_weeks": (edited.get("plan_metadata") or {}).get("total_duration_weeks"),
                        "plan_metadata.total_duration_days": (edited.get("plan_metadata") or {}).get("total_duration_days"),
                        **{
                            f"phases.{index}.duration_days": phase.get("duration_days")
                            for index, phase in enumerate(edited.get("phases") or [])
                            if isinstance(phase, dict)
                        },
                    },
                    "derived": dict(record.get("derived") or {}),
                    "problems": list(record.get("problems") or []),
                }
                fresh["timeline"] = True

        rebind_confirmed_media(reviewed_result, edited)
        selected_rows: list = []
        if decision.registry_selections:
            from app.features.plan_generation.application.canonical_plan_edit import (
                bind_doctor_registry_selections,
            )

            if self._registry_lookup is None:
                raise JobNotApprovable(
                    "Registry selection is unavailable. Reload and try again.",
                    reason=ApprovalRefusal.REGISTRY_SELECTION_UNAVAILABLE,
                )
            rows = self._registry_lookup(set(decision.registry_selections.values()))
            selected_rows = list(rows.values())
            # An English-master plan holds English; its four languages are
            # presentations of it (locale audit D4: a selection was bound in
            # the patient's language into the English master).
            bind_doctor_registry_selections(
                edited, decision.registry_selections, rows,
                "en" if active_contract(reviewed_result) is not None else (job.output_language or ""),
            )
            try:
                GeneratedPlan.model_validate(edited)
            except ValidationError as exc:
                raise JobNotApprovable(
                    "The selected exercise does not form a valid draft.",
                    reason=ApprovalRefusal.REGISTRY_SELECTION_INVALID_DRAFT,
                    details=_validation_details(exc),
                ) from exc
        preserve_unchanged_claim_provenance(reviewed_result, edited)
        # Finalize the stored plan before binding review fingerprints.
        # Canonical language normalization is part of that final content.
        refresh_master_after_edit(reviewed_result, edited, selected_rows, localized,
                                  initial_language=decision.edited_language)
        # WHO CHANGED WHAT. The server's attributed record of this edit,
        # computed from the stored plan, never taken from the client.
        record_edit(
            reviewed_result,
            edited,
            revision=current_revision + 1,
            doctor_id=decision.doctor_id,
            doctor_name=decision.doctor_name,
        )

        # THE DOCTOR'S ACUTE REVIEW DECISION, bound to the plan it permits. A
        # permission recorded on an earlier revision stands while the plan is
        # the plan it permitted, and a client re-sending the flag does not
        # rewrite it; once the plan changed it no longer counts, and the flag in
        # this request (if any) is a new decision on the plan as stored now.
        prior_acute = (edited.get("__meta") or {}).get("acute_review")
        prior_holds = str((prior_acute or {}).get("decision") or "") == ACTIVATION_PERMITTED and is_bound(
            prior_acute, plan_subject(edited)
        )
        if acute_decision is not None and not prior_holds:
            edited.setdefault("__meta", {})["acute_review"] = _acute_permission(
                reviewed_result, acute_decision, decision=decision, revision=current_revision + 1
            )
            fresh["acute"] = True
        # EVERY REVIEW RECORD NAMES THE CONTENT IT REVIEWED (P4). This edit's
        # own records are bound to the content stored now; an earlier record
        # whose content this edit changed is retired with a server entry in
        # `__meta.review_invalidations`, and its item awaits the doctor again.
        # A finding whose item changed is re-identified, so a disposition made
        # on the old content names nothing in this plan.
        rebind_reviews(
            reviewed_result, edited, revision=current_revision + 1, doctor_id=decision.doctor_id, fresh=fresh
        )

        edit_count = await self._jobs.update_result(
            job_id=decision.job_id,
            doctor_id=decision.doctor_id,
            clinic_id=decision.clinic_id,
            result=edited,
            expected_edit_count=decision.expected_edit_count,
        )
        if edit_count == -3:
            raise JobNotApprovable(_EPISODE_NOT_CURRENT, reason=ApprovalRefusal.EPISODE_NOT_CURRENT)
        if edit_count == -2:
            # The same predicate inside the write: an edit that landed between
            # the read above and this UPDATE is refused here, not overwritten.
            raise JobNotApprovable(
                "This plan was edited a moment ago by another reviewer. Reload and repeat your change on the current plan.",
                reason=ApprovalRefusal.STALE_REVISION,
            )
        if edit_count < 0:
            raise JobNotFound(f"Job {decision.job_id} not found on update")
        return PlanEditOutcome(
            job_id=decision.job_id,
            edit_count=edit_count,
            status="succeeded",
        )


# Plan statuses reached through delivery (rehab_plans.status transitions:
# delivered -> active/expired, active -> paused/completed/expired, paused ->
# active/expired).
_DELIVERED_STATUSES = frozenset({"delivered", "active", "paused", "completed", "expired"})


class DeliverPlanUseCase:
    def __init__(self, plan_writer: PlanWriter):
        self._writer = plan_writer

    async def execute(self, request: DeliveryRequest) -> DeliveryOutcome:
        # Authz before publication: the plan must exist in the clinic and
        # belong to the requesting doctor. Owner mismatch -> 403 (not 404) so
        # the doctor cannot publish a colleague's draft; missing -> 404;
        # wrong state -> 409. Keeping the decision here keeps the use case the
        # single authority on the deliver gate.
        ownership = await self._writer.get_plan_ownership(
            plan_id=request.plan_id,
            clinic_id=request.clinic_id,
        )
        if ownership is None:
            raise PlanNotFound(f"Plan {request.plan_id} not found")
        owner_doctor_id, status = ownership[0], ownership[1]
        if owner_doctor_id != request.doctor_id:
            raise TenancyViolation("Plan belongs to a different doctor — cannot deliver")
        # A REPEATED DELIVERY IS ANSWERED FROM THE DELIVERED ROW (C7-12),
        # whatever the plan did next. Replayed only while `delivered`, a retry
        # of the same /deliver (a lost response, a double click) answered 409
        # once the patient's plan was active, paused, completed or expired,
        # although it had been delivered. Every one of those states is reached
        # through delivery and carries its persisted `delivered_at`.
        delivered_at = ownership[3] if len(ownership) == 4 else None
        if status == "delivered" and len(ownership) == 4 and delivered_at is None:
            raise PlanNotDeliverable("Delivered plan has no persisted delivery timestamp")
        if status in _DELIVERED_STATUSES and delivered_at is not None:
            patient_id = ownership[2]
            return DeliveryOutcome(
                plan_id=request.plan_id,
                patient_id=patient_id,
                delivered_at=delivered_at,
                visibility_max_phase=1,
                replayed=True,
            )
        if status != "approved":
            raise PlanNotDeliverable(
                f"Plan is in '{status}' state — only 'approved' plans can be delivered"
            )

        try:
            patient_id, is_revision = await self._writer.mark_delivered(
                plan_id=request.plan_id,
                clinic_id=request.clinic_id,
                doctor_id=request.doctor_id,
            )
        except ValueError as exc:
            raise PlanNotDeliverable(str(exc)) from exc

        try:
            block_drugs = await self._writer.block_drug_titles(
                plan_id=request.plan_id, clinic_id=request.clinic_id
            )
        except Exception:
            logger.exception(
                "[DeliverPlanUseCase] block_drug_titles lookup failed plan=%s",
                request.plan_id,
            )
            block_drugs = []

        # Notification dispatch is a presentation-layer concern (needs a DB
        # session); the route fires plan_delivered + drug_interaction_warning
        # from the outcome. Keeping it out of here preserves application-layer
        # purity (no app.db import).
        return DeliveryOutcome(
            plan_id=request.plan_id,
            patient_id=patient_id,
            delivered_at=datetime.now(timezone.utc),
            visibility_max_phase=1,
            block_drug_titles=tuple(block_drugs),
            is_revision=is_revision,
        )
