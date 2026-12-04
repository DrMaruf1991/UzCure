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
from app.features.plan_generation.application.media_binding import (
    confirmed_media,
    rebind_confirmed_media,
    rebind_positional_metadata,
    validate_video_edits,
)
from app.features.plan_generation.domain import (
    ApprovalDecision,
    ApprovalDecisionKind,
    CriticalAckRequired,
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
)
from app.features.plan_generation.domain.findings import (
    DispositionsIncomplete,
    reconcile_dispositions,
)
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


_ABSTAINING_VERDICTS = {
    "insufficient_information",
    "contraindicated",
    "evidence_unavailable",
}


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


def _blank_required_leaves(result_json: dict) -> list[str]:
    """The paths of a three-layer result's required content that is still blank.

    A required prose leaf the verifier could not get into the patient's script
    is delivered EMPTY for the doctor to write (P1-T8, WRONG_OUTPUT_SCRIPT), and
    a safety-alert section it withheld is the doctor's to write (DOCTOR_COMPLETABLE_
    SECTIONS). Approving either blank would put an empty field in front of a
    patient. Paths only: the refusal never repeats the plan's clinical text.
    """
    blank: list[str] = []
    for index, phase in enumerate(result_json.get("phases") or []):
        if not isinstance(phase, dict):
            continue
        for key in ("phase_name", "goal"):
            if _blank(phase.get(key)):
                blank.append(f"phases.{index}.{key}")
    metadata = result_json.get("plan_metadata")
    if _blank(metadata.get("diagnosis_short") if isinstance(metadata, dict) else None):
        blank.append("plan_metadata.diagnosis_short")
    if _blank(metadata.get("start_date") if isinstance(metadata, dict) else None):
        blank.append("plan_metadata.start_date")
    for section in sorted(DOCTOR_COMPLETABLE_SECTIONS):
        if _blank(result_json.get(section)):
            blank.append(section)
    return blank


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
    if str(timeline_confirmation(result_json).get("state") or "") == TIMELINE_CONFIRMED:
        return []
    paths = [str(path) for path in (record.get("paths") or []) if str(path)]
    return paths or [str(record.get("claim_path") or "plan_metadata.total_duration_weeks")]


from app.features.plan_generation.application.safety_review import (  # noqa: E402
    ACTIVATION_PERMITTED,
    ACUTE_ACTIVATION_REVIEW,
    ACUTE_REVIEW_FLAG,
    acute_review_awaiting_doctor,
    acute_review_decision,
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
    artifact = meta.get("artifact") if isinstance(meta, dict) else None
    rows = artifact.get("disclosure_provenance") if isinstance(artifact, dict) else None
    pending = [
        str(row.get("claim_path") or row.get("disclosure_id") or "")
        for row in (rows or [])
        if isinstance(row, dict) and row.get("verification") == "server_source_sentence"
    ]
    if not pending:
        return []
    confirmation = meta.get("disclosure_confirmation") if isinstance(meta, dict) else None
    if isinstance(confirmation, dict) and str(confirmation.get("state") or "") == DISCLOSURE_CONFIRMED:
        return []
    return pending


SOURCE_PREPARATION_REVIEW_FLAG = "source_preparation_reviewed"
SOURCE_PREPARATION_REVIEWED = "REVIEWED"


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
    safety = meta.get("safety") if isinstance(meta, dict) else None
    notices = safety.get("source_preparation_notices") if isinstance(safety, dict) else None
    pending = [
        str(row.get("code"))
        for row in (notices or [])
        if isinstance(row, dict) and row.get("code") == "SOURCE_PREPARATION_REDACTION"
    ]
    if not pending:
        return []
    review = meta.get("source_preparation_review")
    if isinstance(review, dict) and str(review.get("state") or "") == SOURCE_PREPARATION_REVIEWED:
        return []
    return pending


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
        if isinstance(confirmed, dict) and str(confirmed.get("exercise_id") or "") == present:
            continue
        pending.append(path)
    return pending


MEDIA_QUESTION_STATE = "DOCTOR_MAY_ADD"
MEDIA_ACCEPTED_REASON = "the doctor accepted this without a video"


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
    `_is_media_answer` accepts a bare "https://" and the acceptance token as
    answers because it judges CONFIRMATIONS; here the value is an exercise's
    video_url and must be an address a browser can open (Astra probe)."""
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def _answer_media_questions(
    result_json: dict, accepted_paths: set[str]
) -> tuple[list[str], list[str]]:
    """Resolve the server's media questions against the doctor's answers.

    Mutates ``result_json`` in place for accepted paths: records the Doctor's
    explicit acceptance separately from whether a demonstration would help.
    An unavailable useful video does not become clinically unnecessary.
    Returns (unanswered descriptions, accepted
    paths). A path the doctor accepted that nobody asked about is ignored: it
    answers no question.
    """
    meta = result_json.get("__meta")
    safety = meta.get("safety") if isinstance(meta, dict) else None
    bindings = safety.get("media_bindings") if isinstance(safety, dict) else None
    unanswered: list[str] = []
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
        if video:
            if _is_video_url(video) and confirmed_media(result_json, path, exercise):
                continue  # answered with a video
            # The same test delivery applies: a "." is not a demonstration.
            unanswered.append(
                f"{exercise.get('name') or path} ({path}): "
                + (
                    "preview and confirm the demonstration for this exercise"
                    if _is_video_url(video)
                    else "the video address is not a URL"
                )
            )
            continue
        # The server binding is authoritative. A plain clinical edit cannot
        # answer this question by changing the public display-state field.
        if path in accepted_paths:
            binding["accepted_without_video"] = True
            binding["reason"] = MEDIA_ACCEPTED_REASON
            exercise["media_state"] = "unavailable"
            accepted.append(path)
            continue
        unanswered.append(f"{exercise.get('name') or path} ({path})")
    return unanswered, accepted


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
        if job.status != "succeeded":
            raise JobNotApprovable(
                f"Job is in '{job.status}' state — only 'succeeded' jobs can be approved"
            )
        if not job.result:
            raise JobNotApprovable("Job has no generated plan")

        # Episode currency and reviewed revision precede content gates, so an
        # old tab receives the real reason it cannot approve this document.
        episode_status = getattr(job, "episode_status", None)
        if episode_status is not None and episode_status != "open":
            raise JobNotApprovable(
                "This generation episode is closed or superseded. "
                "Open the current episode and review its plan before approval."
            )

        # -- The revision approved is the revision reviewed --
        # The screen sends the edit_count it loaded. A plan edited since -
        # another tab, a save that landed after the doctor read the page -
        # is a different document, and approving it unseen binds the patient
        # to content nobody reviewed (Astra challenge 2026-09-05, P1). This
        # snapshot check gives the doctor the specific sentence; the claim
        # below repeats the predicate inside the guarded UPDATE, so an edit
        # landing between the two is refused there rather than approved.
        current_revision = int(getattr(job, "edit_count", 0) or 0)
        if decision.expected_edit_count is None:
            raise JobNotApprovable(
                "Approval requires the exact reviewed revision. "
                "Reload the current plan, review it, and submit its revision."
            )
        if current_revision != decision.expected_edit_count:
            raise JobNotApprovable(
                "This plan was edited after you opened it (revision "
                f"{current_revision}, you reviewed revision "
                f"{decision.expected_edit_count}). Reload and review the current plan."
            )

        # ── Fail-closed gate: an abstaining result has NO plan body ──
        # insufficient_information / contraindicated / evidence_unavailable mean the
        # generator deliberately withheld a plan. There is nothing to approve or
        # deliver; the doctor must resolve the abstention_reason (obtain the missing
        # data, get clearance) and re-generate. Blocking here prevents an empty
        # "plan" from ever reaching a patient.
        abstains, reason = _result_abstains(job.result)
        if abstains:
            raise JobNotApprovable(
                "This case was returned as fail-closed (no rehabilitation plan was "
                "generated) and cannot be approved. Resolve the reason and generate "
                "again. Reason: " + (reason or "not specified")
            )

        # ── A plan with no exercise is not a rehabilitation plan (A-CLIN-2) ──
        # P1-T10 stops new ones at generation; this refuses those that
        # succeeded before it (two were approved in production on 2026-09-11).
        if not _has_an_exercise(job.result):
            raise JobNotApprovable(
                "This plan has no exercise in any phase and cannot be approved. Generate it again."
            )

        # ── Required content the doctor must write first (three-layer results) ──
        # Before the claim: a refusal leaves the job exactly as it was, and the
        # doctor edits the named fields and approves again.
        if is_candidate_result(job.result):
            blank = _blank_required_leaves(job.result)
            if blank:
                raise JobNotApprovable(
                    "These required parts of the plan are still empty; write them "
                    "before approving: " + ", ".join(blank)
                )
            unconfirmed = timeline_awaiting_doctor(job.result)
            if unconfirmed:
                raise JobNotApprovable(
                    "The programme length was not independently verified; confirm or edit "
                    "it before approving: " + ", ".join(unconfirmed)
                )
            drafts = exercise_drafts_awaiting_doctor(job.result)
            if drafts:
                raise JobNotApprovable(
                    "These exercises were not independently supported as written and are "
                    "delivered as drafts; confirm, edit or remove each before approving: "
                    + ", ".join(drafts)
                )
            disclosures = disclosures_awaiting_doctor(job.result)
            if disclosures:
                raise JobNotApprovable(
                    "These required disclosures of missing information were not "
                    "independently verified in the plan's language and carry the server's "
                    "own statement; confirm them before approving: " + ", ".join(disclosures)
                )
            if source_preparation_awaiting_doctor(job.result):
                raise JobNotApprovable(
                    "Text after a patient label was withheld from the model because it might "
                    "identify the patient, and the plan was prepared without it. Check the "
                    "original case text, add any clinical information the plan lacks, then "
                    "record your review before approving."
                )
            # GENERATE BROADLY, BLOCK ACTIVATION ONLY WHEN CURRENT SAFETY
            # REQUIRES IT. A plan the first call flagged with a current,
            # unresolved acute condition is complete and reviewable, but it
            # reaches no patient until the doctor has recorded that the care
            # state permits activation (safety_review.py). The warning itself
            # stays on the signed artifact after the decision.
            if acute_review_awaiting_doctor(job.result):
                raise JobNotApprovable(
                    "This plan carries a possible current acute or emergency condition. "
                    "Record your acute review decision (activation permitted, with your "
                    "note) before approving it for the patient."
                )

        # ── Warn-Never-Block CRITICAL acknowledgment gate (mobile/web parity) ──
        # A "Block"-severity drug interaction in THIS patient's generated plan is
        # a CRITICAL per-patient condition (NOT a hardcoded rule). The doctor must
        # explicitly acknowledge it before approval. This mirrors the legacy
        # /plan-approval gate so both clients enforce the same approval-time
        # safety. It never permanently blocks — acknowledging proceeds.
        # -- Warn-Never-Block CRITICAL acknowledgment gate (mobile/web parity) --
        # A "Block"-severity drug interaction in THIS patient's generated plan is
        # a CRITICAL per-patient condition (NOT a hardcoded rule). The doctor must
        # explicitly acknowledge it before approval. It never permanently blocks.
        # Checked BEFORE anything is persisted: a refusal here must leave the job
        # exactly as it was, so the doctor's retry quotes the same revision.
        if _result_has_block_ddi(job.result) and not decision.critical_safety_acknowledged:
            raise CriticalAckRequired(
                "This plan contains a CRITICAL safety condition (an emergency-level "
                "drug interaction for this patient). The approving doctor must review "
                "and acknowledge it before approval. Approval proceeds once acknowledged."
            )

        # -- Every media question the server asked has an answer --
        # A DOCTOR_MAY_ADD exercise is a question: add a demonstration, or
        # accept it without one. candidate_delivery refuses to deliver an
        # unanswered one, so approving it silently produced an approved plan
        # that could not reach the patient and no control left to fix it.
        # Resolved in memory here; persisted only after the claim succeeds.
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
            raise JobNotApprovable(str(exc)) from exc
        if dispositions:
            meta = dict(result_json.get("__meta") or {})
            meta["finding_dispositions"] = dispositions
            result_json["__meta"] = meta
        unanswered, accepted = _answer_media_questions(
            result_json, set(decision.media_accepted_without_video)
        )
        if unanswered:
            raise JobNotApprovable(
                "These exercises still need a decision about their demonstration video "
                "(add a video, or accept the exercise without one): " + "; ".join(unanswered)
            )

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
                "no longer in 'succeeded' state. Reload and review the current plan."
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

        if accepted or dispositions:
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
            raise JobNotApprovable(f"Job is in '{job.status}' state — cannot reject")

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
            raise JobNotApprovable(f"Job is in '{job.status}' state — cannot edit")
        # Edit the same authority projection the Doctor reviewed. Otherwise an
        # unrelated save would restore the old BOUND flag from stored metadata.
        from app.features.plan_generation.application.media_binding import project_media_authority
        reviewed_result = await self._media_review_lookup(job.result or {}) if self._media_review_lookup else project_media_authority(job.result or {})
        reviewed_result = without_retired_plan_fields(reviewed_result)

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
                f"{decision.expected_edit_count}). Reload and repeat your change on the current plan."
            )

        try:
            GeneratedPlan.model_validate(decision.edited_result)
        except ValidationError as exc:
            raise JobNotApprovable(
                f"Edited plan failed schema validation: {exc.errors()[0].get('msg')}"
            ) from exc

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
        # Source excerpts and their authority describe the recorded input,
        # not editable treatment recommendations. A client cannot rewrite a
        # quotation or promote an extraction to an accepted clinical record.
        # Corrections belong in the attributed Patient360 intake workflow.
        if "case_facts" in reviewed_result:
            edited["case_facts"] = deepcopy(reviewed_result["case_facts"])
        else:
            edited.pop("case_facts", None)
        try:
            validate_video_edits(reviewed_result, edited)
        except ValueError as exc:
            raise JobNotApprovable(str(exc)) from exc
        stored_meta = reviewed_result.get("__meta")
        if isinstance(stored_meta, dict):
            edited["__meta"] = deepcopy(stored_meta)
        else:
            edited.pop("__meta", None)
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
        # THE DOCTOR'S ACUTE REVIEW DECISION. Same shape as the confirmations:
        # the flag is consumed, never stored as plan content; the record names
        # the decision, the doctor, the revision and the doctor's own note, and
        # the signed warning in `__meta.artifact.safety_review` is untouched.
        acute_decision = (
            metadata.pop(ACUTE_REVIEW_FLAG, None) if isinstance(metadata, dict) else None
        )
        already_permitted = (
            str(acute_review_decision(reviewed_result).get("decision") or "") == ACTIVATION_PERMITTED
        )
        # A client that re-sends the flag with a later edit does not rewrite the
        # recorded decision: the first permission, its doctor and revision stand.
        if acute_decision is not None and not already_permitted:
            if safety_review_record(reviewed_result).get("state") != ACUTE_ACTIVATION_REVIEW:
                raise JobNotApprovable("This plan has no acute review to decide.")
            if not isinstance(acute_decision, dict) or (
                str(acute_decision.get("decision") or "") != ACTIVATION_PERMITTED
            ):
                raise JobNotApprovable(
                    "The only acute review decision that can be recorded is that activation is permitted."
                )
            note = str(acute_decision.get("note") or "").strip()
            if not note:
                raise JobNotApprovable(
                    "Write a note saying how the acute concern was assessed before permitting activation."
                )
            edited.setdefault("__meta", {})["acute_review"] = {
                "decision": ACTIVATION_PERMITTED,
                "note": note[:2000],
                "revision": current_revision + 1,
                "doctor_id": decision.doctor_id,
                "doctor_name": decision.doctor_name,
                "at": datetime.now(timezone.utc).isoformat(),
                "concerns": [
                    str(row.get("rule_id") or "")
                    for row in safety_review_record(reviewed_result).get("concerns") or []
                    if isinstance(row, dict)
                ],
            }
        if disclosures_confirmed and disclosures_awaiting_doctor(reviewed_result):
            edited.setdefault("__meta", {})["disclosure_confirmation"] = {
                "state": DISCLOSURE_CONFIRMED,
                "revision": current_revision + 1,
                "doctor_id": decision.doctor_id,
                "at": datetime.now(timezone.utc).isoformat(),
                "claim_paths": disclosures_awaiting_doctor(reviewed_result),
            }
        if source_preparation_reviewed and source_preparation_awaiting_doctor(reviewed_result):
            edited.setdefault("__meta", {})["source_preparation_review"] = {
                "state": SOURCE_PREPARATION_REVIEWED,
                "revision": current_revision + 1,
                "doctor_id": decision.doctor_id,
                "at": datetime.now(timezone.utc).isoformat(),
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
                record[path] = {
                    "exercise_id": exercise_id,
                    "revision": current_revision + 1,
                    "doctor_id": decision.doctor_id,
                    "at": datetime.now(timezone.utc).isoformat(),
                }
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

        rebind_confirmed_media(reviewed_result, edited)
        if decision.registry_selections:
            from app.features.plan_generation.application.canonical_plan_edit import (
                bind_doctor_registry_selections,
            )

            if self._registry_lookup is None:
                raise JobNotApprovable("Registry selection is unavailable. Reload and try again.")
            rows = self._registry_lookup(set(decision.registry_selections.values()))
            bind_doctor_registry_selections(
                edited, decision.registry_selections, rows, job.output_language or ""
            )
            try:
                GeneratedPlan.model_validate(edited)
            except ValidationError as exc:
                raise JobNotApprovable("The selected exercise does not form a valid draft.") from exc
        preserve_unchanged_claim_provenance(reviewed_result, edited)
        # WHO CHANGED WHAT. The server's attributed record of this edit,
        # computed from the stored plan, never taken from the client.
        record_edit(
            reviewed_result,
            edited,
            revision=current_revision + 1,
            doctor_id=decision.doctor_id,
            doctor_name=decision.doctor_name,
        )

        edit_count = await self._jobs.update_result(
            job_id=decision.job_id,
            doctor_id=decision.doctor_id,
            clinic_id=decision.clinic_id,
            result=edited,
            expected_edit_count=decision.expected_edit_count,
        )
        if edit_count == -2:
            # The same predicate inside the write: an edit that landed between
            # the read above and this UPDATE is refused here, not overwritten.
            raise JobNotApprovable(
                "This plan was edited a moment ago by another reviewer. Reload and repeat your change on the current plan."
            )
        if edit_count < 0:
            raise JobNotFound(f"Job {decision.job_id} not found on update")
        return PlanEditOutcome(
            job_id=decision.job_id,
            edit_count=edit_count,
            status="succeeded",
        )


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
        if status == "delivered" and len(ownership) == 4:
            patient_id, delivered_at = ownership[2], ownership[3]
            if delivered_at is None:
                raise PlanNotDeliverable("Delivered plan has no persisted delivery timestamp")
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
