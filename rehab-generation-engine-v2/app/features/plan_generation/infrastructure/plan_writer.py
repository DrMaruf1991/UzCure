"""SQL implementation of PlanWriter (Stage K).

Atomic copy of an approved ``plan_generation_jobs.result_json`` into the
canonical ``rehab_plans`` tree. Single transaction — partial writes would
leave the patient with inconsistent visibility / medication state.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Mapping

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from app.core.clinic_time import clinic_date_of
from app.core.db_thread import db_in_thread
from app.core.encryption import blind_index_field, get_encryptor
from app.domain.plan.lifecycle import ACTIVE_STATUSES, PlanStatus
from app.features.plan_generation.application.ports import (
    PlanWriteResult,
    PlanWriter,
)
from app.features.plan_generation.domain import PlanLanguage
from app.features.plan_generation.domain.errors import SignedArtifactMismatch
from app.features.plan_generation.engine_identity import ENGINE_VERSION
from app.features.plan_generation.application.media_binding import confirmed_media
from app.features.plan_generation.application.plan_signature import (
    ENCRYPTED_ELSEWHERE as _ENCRYPTED_ELSEWHERE,
    signed_object,
)
from app.features.plan_generation.application.patient_projection import (
    patient_exercise_row,
    patient_phase_row,
)
from app.models.patient_medication import PatientMedication
from app.services.exercise_schedule import (
    CADENCE_NOT_STATED,
    resolve_days_per_week,
    runs_on,
)
from app.services.medication_schedule import (
    parse_course_duration_days,
    proposed_course_window,
)
from app.services.prescription_time import (
    TIMING_FIELDS,
    punctuated_clock_list,
    structured_dose_times,
    structured_timing,
)
from app.services.prescription_time import exact_duration_days

logger = logging.getLogger(__name__)


# Where the server's own record of the approval lives, inside the plan's
# ai_raw_response. A separate table would need a migration and would put the
# approval and the thing approved in two rows that can diverge; here they commit
# together or not at all. The key is dunder-prefixed for the same reason
# `__meta` is: it is the server's record, never plan content.
DELIVERY_APPROVAL_KEY = "__delivery_approval"


def _as_json_object(value: Any) -> dict[str, Any]:
    """``ai_raw_response`` as a dict, whatever the driver handed back.

    The column is ``JSON`` and is written from raw SQL as a serialized string.
    psycopg2 deserializes a ``json`` column on read; a driver that does not
    (SQLite, and any raw text() read that bypasses the ORM type) hands back the
    string. ``_mark_delivered_sync`` had three readers of the same value and only
    two of them parsed a string, so the third silently read an empty value. One
    coercion, used by every reader, is what stops that from being reintroduced.
    """
    if isinstance(value, dict):
        return value
    if isinstance(value, (str, bytes)):
        import json as _json

        try:
            parsed = _json.loads(value)
        except (ValueError, TypeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def candidate_safety_block(result_json: Any) -> dict[str, Any] | None:
    """``__meta.safety`` when this result came from the three-layer pipeline.

    None for an incumbent result, which is what keeps the delivery gate below
    off every plan generated before the candidate existed.
    """
    meta = result_json.get("__meta") if isinstance(result_json, dict) else None
    safety = meta.get("safety") if isinstance(meta, dict) else None
    if not isinstance(safety, dict):
        return None
    if str(safety.get("pipeline") or "") != CANDIDATE_PIPELINE:
        return None
    return safety


from app.features.plan_generation.application.candidate_delivery import (  # noqa: E402
    ACCEPTED_WITHOUT_VIDEO,
    CANDIDATE_PIPELINE,
    confirmed_asset_answer,
)


def media_confirmations_from_plan(result_json: dict[str, Any], bindings: Any) -> dict[str, str]:
    """The doctor's answers to the media questions, read from what they approved.

    A DOCTOR_MAY_ADD binding is a question the server put to the doctor about one
    exercise. `candidate_delivery` accepts exactly two answers: the asset the
    doctor confirmed (`confirmed-asset:<id>`, D-21), or the literal acceptance
    of the absence.

    A doctor who previews and confirms a video (media_routes) records it in
    `__meta.confirmed_media`, and `_write_sync` below persists it as
    `video_source='doctor_added'`.
    The second answer is the approve request's `media_accepted_without_video`,
    which approval records on the binding as `accepted_without_video`. Any other
    question stays UNANSWERED here and `may_deliver` refuses the delivery by name.
    Deriving an answer from the act of approving, or from the exercise's display
    `media_state`, would turn the question into a formality.

    Paths are the positional ones `bind_media` used — `phases.{i}.exercises.{j}`
    over the plan body — so they index the same arrays it indexed.
    """
    asked = [
        str(binding.get("claim_path") or "")
        for binding in (bindings or [])
        if isinstance(binding, dict) and str(binding.get("media_state") or "") == "DOCTOR_MAY_ADD"
    ]
    phases = result_json.get("phases") or []
    review_meta = result_json.get("__meta") or {}
    review_safety = review_meta.get("safety") or {}
    reviewed_bindings = review_safety.get("media_bindings") or []
    answers: dict[str, str] = {}
    for path in asked:
        parts = path.split(".")
        if len(parts) != 4 or parts[0] != "phases" or parts[2] != "exercises":
            continue
        try:
            phase_index, exercise_index = int(parts[1]), int(parts[3])
        except ValueError:
            continue
        if not (0 <= phase_index < len(phases)):
            continue
        exercises = (phases[phase_index] or {}).get("exercises") or []
        if not (0 <= exercise_index < len(exercises)):
            continue
        exercise = exercises[exercise_index] or {}
        url = str(exercise.get("video_url") or "").strip()
        if url:
            # HX CC, D-21: the answer names the asset this plan's doctor
            # confirmed for this exact exercise, never the address. A URL
            # nobody confirmed is no answer (and is never persisted).
            confirmed = ((review_meta.get("confirmed_media") or {}).get(path)) or {}
            if confirmed_media(result_json, path, exercise):
                answers[path] = confirmed_asset_answer(str(confirmed.get("asset_id")))
        elif any(
            isinstance(binding, dict)
            and binding.get("claim_path") == path
            and binding.get("accepted_without_video") is True
            for binding in reviewed_bindings
        ):
            answers[path] = ACCEPTED_WITHOUT_VIDEO
        # The exercise's public `media_state` is a display field and never an
        # answer (C7-9): a "not_required" branch here read it as the doctor's
        # acceptance, which only the binding's recorded `accepted_without_video`
        # (approval_use_case._answer_media_questions) is.
    return answers


def delivery_view(
    *,
    subject: dict[str, Any],
    media_bindings: Any,
    phases: list[dict[str, Any]],
    verdict: str,
    signature: str = "",
    approval_state: str = "",
    approved_by: Any = None,
    approved_at: Any = None,
    legacy_signed_rules: list[Any] | None = None,
) -> dict[str, Any]:
    """What the patient will actually receive, in the shape `may_deliver` reads.

    THE ARTIFACT THE PIPELINE SIGNED DESCRIBES THE PLAN BEFORE REVIEW. It is
    persisted once in the server-owned `__meta.artifact` (§8.3) and verified at
    approval by `verified_pipeline_signature`, but a doctor edit changes the
    plan body after that signature was taken, so the signed artifact cannot
    stand for what the patient receives.

    This is therefore signed over content the SERVER holds and the patient will
    be served from: the persisted phase and exercise rows and the patient the
    plan is bound to. Signed with the pipeline's own signing function, so the
    rule delivery enforces is the same rule, applied to the artifact
    persistence actually has.

    `legacy_signed_rules`: an approval recorded before 2026-10-01 also signed
    the plan's compiled home-monitoring rules into this view (a section retired
    that day). The delivery guard passes them back verbatim from that approval
    record so its signature still verifies; nothing compiles, writes or acts on
    them. A new approval signs none.

    `disposition` is derived rather than asserted: an abstaining verdict never
    reaches approval (`_result_abstains`), and `caution` is a plan that proceeded
    with a warning, not one that was held.
    """
    proceeded = str(verdict or "").strip().lower() in {"proceed", "caution"}
    view: dict[str, Any] = {
        "disposition": "PROCEED" if proceeded else (verdict or "unknown").upper(),
        "approval_state": approval_state,
        "approved_by": approved_by,
        "approved_at": approved_at,
        "artifact_signature": signature,
        "subject": dict(subject),
        "media_bindings": [b for b in (media_bindings or []) if isinstance(b, dict)],
        # `plan.phases` rather than a private name: this is the shape
        # `candidate_delivery.deliverable_exercises` already reads, so a review
        # surface can render the approved content without a second vocabulary.
        "plan": {"phases": phases},
    }
    if legacy_signed_rules is not None:
        view["monitoring"] = list(legacy_signed_rules)
    return view


def verified_pipeline_signature(result_json: Mapping[str, Any]) -> str:
    """The signature of the artifact the pipeline persisted, recomputed (§8.3).

    Empty for a result generated before the artifact was persisted. A persisted
    artifact that no longer matches its own signature refuses the approval.
    """
    stored = (result_json.get("__meta") or {}).get("artifact")
    if not isinstance(stored, dict):
        return ""
    from app.features.plan_generation.application.candidate_pipeline import signature_matches

    if not signature_matches(stored, stored.get("artifact_signature")):
        raise SignedArtifactMismatch(
            "This plan's generation record does not match its signature, so it cannot be "
            "approved. Generate the plan again."
        )
    return str(stored["artifact_signature"])


def _without_artifact(result_json: dict[str, Any]) -> dict[str, Any]:
    """The job result as the plan row stores it: without the signed artifact or the patient's name.

    `rehab_plans.ai_raw_response` is a plain JSON column that the doctor's plan
    view returns whole (`GET /plans/{id}/full`). The artifact is the approval
    gate's evidence, and the gate reads the job's encrypted copy, so the plan
    row has no reader for it.

    THE NAME STAYS ENCRYPTED (E5-1). `plan_metadata.patient_name` is bound from
    the encrypted `users` row for the doctor's job screen, which reads the job's
    encrypted result. Copied here it sat in plaintext in every approved plan;
    the plan row keeps `patient_id`, the identity, and no reader takes the name
    from it. Recovery fingerprints both sides through this function, so a row
    written before this change still matches its job.

    SO DOES THE DIAGNOSIS (E5-1 diagnosis, W6-e; ledger/decisions.md). The same
    row stores it in `rehab_plans.diagnosis` (EncryptedText + blind index); the
    plaintext `plan_metadata.diagnosis_short` copy is blanked. The doctor's plan
    view takes the diagnosis from that column (`GET /plans/{id}/full`
    "diagnosis"), and the review screen reads the job's encrypted result.

    AND NO CASE TEXT FROM THE SAFETY META (C1-10). `__meta.safety` keys that
    carry case-derived or authored text (SAFETY_META_CASE_TEXT_KEYS) stay in the
    job's encrypted result; no plan-row reader uses them (the review screen
    reads `disclosure_provenance` from the job's artifact).
    """
    out = result_json
    meta = out.get("__meta")
    if isinstance(meta, dict) and "artifact" in meta:
        out = {**out, "__meta": {k: v for k, v in meta.items() if k not in {"artifact", "clinical_master", "plan_presentations"}}}
        meta = out["__meta"]
    safety = meta.get("safety") if isinstance(meta, dict) else None
    if isinstance(safety, dict) and SAFETY_META_CASE_TEXT_KEYS & safety.keys():
        out = {
            **out,
            "__meta": {
                **meta,
                "safety": {k: v for k, v in safety.items() if k not in SAFETY_META_CASE_TEXT_KEYS},
            },
        }
    plan_meta = out.get("plan_metadata")
    if isinstance(plan_meta, dict):
        blanked = {key: "" for key in _ENCRYPTED_ELSEWHERE if plan_meta.get(key)}
        if blanked:
            out = {**out, "plan_metadata": {**plan_meta, **blanked}}
    return out


# `__meta.safety` keys holding case-derived or authored text
# (candidate_runner.candidate_safety_meta); kept only in the job's encrypted result.
SAFETY_META_CASE_TEXT_KEYS = frozenset(
    {
        "disclosure_provenance",
        "disclosed_absences",
        "evidence_query_audit",
        "evidence_need_routing",
        "safety_domain_audit",
        "registry_names_rebound",
    }
)

# plan_metadata keys whose value the plan row keeps only encrypted elsewhere
# (users.full_name; rehab_plans.diagnosis) are never copied into the plain JSON:
# `_ENCRYPTED_ELSEWHERE`, defined once in application/plan_signature.py.


def next_plan_version(db, patient_id: int, clinic_id: int) -> float:
    """The next version number for a patient's plan in this clinic.

    Shared by the AI delivery path and the two manual creation endpoints, all
    three of which wrote the literal 1.0 -- so a patient's fifth plan claimed to
    be their first, and "which version is this patient on" had no answer in the
    data.

    Follows `RehabPlan.create_new_version`'s +0.1 step rather than inventing a
    second convention. A patient with no plans gets 1.0, not 0.1. Callers that
    hold the plan_current advisory lock (the delivery path) get a read that
    cannot go stale before their INSERT; the manual endpoints race only with
    themselves, and a duplicate version there is cosmetic, not clinical.
    """

    # ORM rather than text(): this runs on the two manual creation endpoints as
    # well as the delivery path, and it is the shape their sessions already
    # speak. Raw SQL here also made the version read indistinguishable from the
    # writer's own statements to anything inspecting them.
    from sqlalchemy import func as _func

    from app.models.rehab_plan import RehabPlan as _RehabPlan

    current = (
        db.query(_func.max(_RehabPlan.version_number))
        .filter(
            _RehabPlan.patient_id == patient_id,
            _RehabPlan.clinic_id == clinic_id,
        )
        .scalar()
    )
    return max(1.0, round(float(current or 0.0) + 0.1, 2))


class SqlPlanWriter(PlanWriter):
    def _next_version(self, patient_id: int, clinic_id: int) -> float:
        """The next version number for this patient in this clinic.

        Read under the caller's advisory lock, which serializes approve/deliver
        for the same clinic+patient, so MAX cannot be stale by the time the
        INSERT lands.

        Follows `RehabPlan.create_new_version`'s +0.1 step rather than inventing
        a second convention. A patient with no plans gets 1.0, not 0.1.
        """

        return next_plan_version(self._db, patient_id, clinic_id)

    def __init__(self, db: Session, *, commit_on_write: bool = True):
        self._db = db
        self._commit_on_write = commit_on_write
        self._media_records = None

    def _finish_write(self) -> None:
        if self._commit_on_write:
            self._db.commit()
        else:
            self._db.flush()

    async def write_approved_plan(
        self,
        *,
        job_id: str,
        doctor_id: int,
        clinic_id: int,
        result_json: dict[str, Any],
        approved_by_id: int,
    ) -> PlanWriteResult:
        # A DEADLOCK IS NOT A FAILED APPROVAL.
        #
        # This is the highest-contention write in the product: one transaction
        # inserting the plan, its phases, its exercises and its medications,
        # running concurrently for overlapping patients across doctors and
        # clinics. PostgreSQL breaks a deadlock by aborting a victim, and the
        # application had no handling for SQLSTATE 40P01 anywhere -- so the
        # victim reached the doctor as a failed approval of work that was
        # entirely valid and would have succeeded milliseconds later.
        #
        # Retrying is correct here specifically because `_write_sync` is
        # all-or-nothing: it rolls back on any exception, so an aborted attempt
        # persisted nothing and the unit can simply be run again.
        from app.core.db_retry import retry_on_deadlock

        def _attempt() -> PlanWriteResult:
            return self._write_sync(
                job_id=job_id,
                doctor_id=doctor_id,
                clinic_id=clinic_id,
                result_json=result_json,
                approved_by_id=approved_by_id,
            )

        if not self._commit_on_write:
            # The composite operation retries its ENTIRE transaction. Retrying
            # only this writer after rollback would lose the approval row lock.
            return await db_in_thread(_attempt)
        return await db_in_thread(
            lambda: retry_on_deadlock(
                _attempt,
                label="write_approved_plan",
                on_retry=self._db.rollback,
            )
        )

    async def mark_delivered(
        self,
        *,
        plan_id: int,
        clinic_id: int,
        doctor_id: int,
    ) -> tuple[int, bool]:
        return await db_in_thread(
            lambda: self._mark_delivered_sync(
                plan_id=plan_id, clinic_id=clinic_id, doctor_id=doctor_id
            )
        )

    async def get_plan_ownership(
        self,
        *,
        plan_id: int,
        clinic_id: int,
    ) -> tuple[int | None, str, int, datetime | None] | None:
        return await db_in_thread(
            lambda: self._get_plan_ownership_sync(plan_id=plan_id, clinic_id=clinic_id)
        )

    def _write_sync(
        self,
        *,
        job_id: str,
        doctor_id: int,
        clinic_id: int,
        result_json: dict[str, Any],
        approved_by_id: int,
    ) -> PlanWriteResult:
        from app.features.plan_generation.application.presentation_authority import (
            active_contract, require_requested_presentation, project_presentation,
        )
        contract = active_contract(result_json)
        if contract is not None:
            require_requested_presentation(result_json)
            result_json, presentation = project_presentation(result_json, contract[1]["requested_language"])
        else:
            presentation = None
        meta = result_json.get("plan_metadata") or {}
        phases = result_json.get("phases") or []
        meds = result_json.get("medication_schedule") or []

        patient_id = self._resolve_patient_id(job_id=job_id, clinic_id=clinic_id)
        output_language = presentation["displayed_language"] if presentation else self._resolve_output_language(job_id=job_id)
        start_date = _parse_date(meta.get("start_date"))
        diagnosis = diagnosis_or_fallback(meta.get("diagnosis_short"), output_language)
        encrypted_diagnosis = get_encryptor().encrypt(diagnosis)
        diagnosis_hash = blind_index_field(diagnosis, context="rehab_plans.diagnosis")
        duration_weeks = _coerce_int(meta.get("total_duration_weeks")) or None
        duration_days = _coerce_int(meta.get("total_duration_days")) or None
        plan_text = _short_plan_text(result_json, output_language)

        try:
            # Before the first write, including non-HTTP callers. Keep inside
            # the transaction's error boundary so a refusal rolls back an
            # enclosing approval claim as well as any writer changes.
            verified_pipeline_signature(result_json)
            self._prepare_media_authority(result_json, job_id=job_id, doctor_id=doctor_id, clinic_id=clinic_id)
            # The writer re-checks the approval's recorded decisions against the
            # one gate predicate (domain/review_gate.needs_decision via
            # reconcile_dispositions), for every result: a finding that needs
            # a decision is never written without one, whatever plan-level
            # flag the artifact carries.
            review_meta = result_json.get("__meta") or {}
            from app.features.plan_generation.domain.findings import reconcile_dispositions

            reconcile_dispositions(result_json, review_meta.get("finding_dispositions") or [])
            now = datetime.now(timezone.utc)
            # A PLAN APPROVED WITHOUT A DOCTOR-SET START DATE STARTS ON THE
            # APPROVAL DATE (PL-8, ledger/decisions.md). The author never sets
            # one (the engine does not infer a start from the case), so the
            # column was NULL on 20/20 plans and every plan needed a date edit
            # before approval. The default is the clinic calendar day of the
            # approval, a scheduling fact, not clinical content; a date the
            # doctor set always wins, and it stays editable after approval.
            if start_date is None:
                start_date = clinic_date_of(now)

            # Design 1: approve writes a fully-formed but INVISIBLE plan. The
            # patient still sees their current plan until an explicit DELIVER.
            # Supersede of the prior plan, medication activation, and phase-1
            # daily_tasks all move to _mark_delivered_sync (the real gate).
            # Nothing here mutates is_current_version on an existing plan, so no
            # concurrency window opens at approve — but the advisory lock is
            # retained (transaction-scoped) to serialize approve vs deliver on
            # the same patient and keep the lock contract identical across both.
            self._db.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
                {"lock_key": f"plan_current:{clinic_id}:{patient_id}"},
            )

            # EVERY PLAN THIS PATIENT HAD WAS v1.0.
            #
            # The literal `1.0` was written into the INSERT below, so a patient's
            # fifth plan claimed to be their first. `plan_approval` renders
            # "Plan {id} (v{version})" and the doctor's plan view shows it, so
            # two plans a month apart were indistinguishable by version, and any
            # question of the form "which version is the patient on" had no
            # answer in the data.
            #
            # `RehabPlan.create_new_version` already defines the convention
            # (+0.1), so this follows it rather than inventing a second one. The
            # read is safe under the advisory lock taken immediately above, which
            # serializes approve/deliver for this clinic+patient.
            next_version = self._next_version(patient_id, clinic_id)

            plan_row = self._db.execute(
                text(
                    """
                    INSERT INTO rehab_plans
                        (version_number, is_current_version, is_approved,
                         approved_at, approved_by_id, patient_id, doctor_id,
                         diagnosis, diagnosis_hash, plan_text, duration_weeks, duration_days,
                         total_phases, current_phase_number, status, clinic_id,
                         output_language, ai_provider, ai_raw_response,
                         engine_version, planned_start_date, created_at,
                         updated_at, activated_at)
                    VALUES
                        (:version_number, false, true, :approved_at, :approved_by_id,
                         :patient_id, :doctor_id, :diagnosis, :diagnosis_hash, :plan_text,
                         :duration_weeks, :duration_days, :total_phases, 1,
                         'approved', :clinic_id, :output_language,
                         :ai_provider, :ai_raw_response, :engine_version,
                         :planned_start_date, :now, :now, :now)
                    RETURNING id
                    """
                ),
                {
                    "version_number": next_version,
                    "approved_at": now,
                    "approved_by_id": approved_by_id,
                    "patient_id": patient_id,
                    "doctor_id": doctor_id,
                    "diagnosis": encrypted_diagnosis,
                    "diagnosis_hash": diagnosis_hash,
                    "plan_text": plan_text,
                    "duration_weeks": duration_weeks,
                    "duration_days": duration_days,
                    "total_phases": len(phases),
                    "clinic_id": clinic_id,
                    "output_language": output_language,
                    "ai_raw_response": _json_dumps(_without_artifact(result_json)),
                    "ai_provider": authoring_provider(result_json),
                    "planned_start_date": start_date,
                    "engine_version": ENGINE_VERSION,
                    "now": now,
                },
            ).first()
            plan_id = int(plan_row[0])

            phase_rows: list[tuple[int, int]] = []
            for phase in phases:
                phase_number = _coerce_int(phase.get("phase_number"), default=1) or 1
                p_row = self._db.execute(
                    text(
                        """
                        INSERT INTO rehab_phases
                            (plan_id, phase_number, phase_name, is_current,
                             expected_duration_days, clinical_goals,
                             entry_criteria, exit_criteria, regression_criteria,
                             clinic_id,
                             created_at, updated_at)
                        VALUES
                            (:plan_id, :phase_number, :phase_name, :is_current,
                             :expected_duration_days, :goal,
                             :entry_criteria, :exit_criteria, :regression_criteria,
                             :clinic_id,
                             :now, :now)
                        RETURNING id, phase_number
                        """
                    ),
                    {
                        "plan_id": plan_id,
                        # The patient's phase row, from the one mapping the
                        # preview shares (application/patient_projection.py).
                        **patient_phase_row(phase, phase_number=phase_number),
                        "clinic_id": clinic_id,
                        "now": now,
                    },
                ).first()
                phase_rows.append((int(p_row[0]), int(p_row[1])))

            # Registry provenance survives via the __meta sidecar (to_api_dict
            # strips exercise_id from the public phases). The resolver matches each
            # exercise back to its registry id by (phase_number, NAME) — edit-stable
            # across a composer delete/reorder — with (phase_number, index) and any
            # on-dict id as legacy fallbacks; an unmatched exercise → "" (invented).
            _resolve_prov = _build_provenance_resolver(result_json)
            # CON: the plan's restrictions for all activity reach every card.
            from app.features.plan_generation.application.case_restrictions import binding_alert_texts

            bound_restrictions = binding_alert_texts(result_json)

            exercise_count = 0
            for phase_index, ((rehab_phase_id, phase_number), phase) in enumerate(
                zip(phase_rows, phases, strict=True)
            ):
                for ex_index, exercise in enumerate(phase.get("exercises") or []):
                    exercise_id = _resolve_prov(phase_number, ex_index, exercise)
                    video_url, thumbnail_url, video_source = self._media_for_exercise(
                        result_json,
                        f"phases.{phase_index}.exercises.{ex_index}",
                        exercise_id,
                        exercise,
                    )
                    # RECORD WHERE THE MEDIA CAME FROM.
                    #
                    # A doctor-attached video already WINS over the registry
                    # lookup above, but the persisted row recorded no origin --
                    # `video_source` existed on plan_exercises and was never
                    # written -- so a link one doctor pasted onto one patient's
                    # plan was indistinguishable from canonical UzCure registry
                    # media downstream. Owner architecture requires the two to
                    # stay explicitly separable, and that doctor-added media
                    # never silently acquire canonical status.
                    #
                    # `registry` is recorded only when a video was actually
                    # found: absent media stays NULL, because "no video" is a
                    # valid, complete exercise state and must not be dressed up
                    # as a sourced one.
                    self._db.execute(
                        text(
                            """
                            INSERT INTO plan_exercises
                                (plan_id, phase_number, exercise_name,
                                 exercise_id, sets, reps, duration_minutes,
                                 hold_seconds, stop_if_pain_exceeds,
                                 frequency, days_per_week,
                                 precautions, contraindications,
                                 exercise_description,
                                 evidence_source, evidence_level, video_url,
                                 thumbnail_url, video_source, sort_order,
                                 is_active, clinic_id,
                                 created_at, updated_at)
                            VALUES
                                (:plan_id, :phase_number, :exercise_name,
                                 :exercise_id, :sets, :reps, :duration_minutes,
                                 :hold_seconds, :stop_if_pain_exceeds,
                                 :frequency, :days_per_week,
                                 :precautions, :contraindications,
                                 :exercise_description,
                                 :evidence_source, :evidence_level, :video_url,
                                 :thumbnail_url, :video_source, :sort_order,
                                 true, :clinic_id,
                                 :now, :now)
                            """
                        ),
                        {
                            "plan_id": plan_id,
                            # The patient's exercise card, from the one mapping
                            # the preview shares (application/patient_projection.py).
                            **patient_exercise_row(
                                exercise,
                                phase_number=phase_number,
                                ex_index=ex_index,
                                exercise_id=exercise_id,
                                video_url=video_url,
                                thumbnail_url=thumbnail_url,
                                video_source=video_source,
                                bound_restrictions=bound_restrictions,
                            ),
                            "clinic_id": clinic_id,
                            "now": now,
                        },
                    )
                    exercise_count += 1

            # The plan's medications become the patient's real, reminder-firing
            # record via patient_medications, created (pending reconciliation) at
            # DELIVER by _create_patient_medications from this plan's ai_raw. The
            # legacy medication_schedules table was a dead parallel copy (no live
            # reader — the reminder crons, the Patient360 snapshot and the
            # patient med UI all read patient_medications), so it is no longer
            # written here. medication_count is retained for the approve log only.
            medication_count = sum(1 for m in meds if isinstance(m, dict))

            # EVERY DISPLAY SWITCH IS STATED (OM-86 / E5-13). The real schema
            # added show_today, show_rest_days, phase_unlock_mode,
            # require_doctor_approval, auto_lock_on_red_flag and is_locked with
            # no server default (v817), and the model's defaults apply to ORM
            # inserts only, so this raw INSERT stored NULL in all six; a NULL
            # show_rest_days reads as false and hid the patient's rest days.
            # The values are the model's own declared defaults, read from it.
            # The three patient message columns stay NULL: their model defaults
            # are English literals, and the patient reads ru/uz/uz-Cyrl too.
            switches = _visibility_switch_defaults()
            self._db.execute(
                text(
                    """
                    INSERT INTO plan_visibility_rules
                        (plan_id, patient_id, max_visible_phase,
                         current_unlocked_phase, unlock_mode,
                         auto_progress_enabled, updated_by, clinic_id,
                         show_today, show_rest_days, phase_unlock_mode,
                         require_doctor_approval, auto_lock_on_red_flag,
                         is_locked, created_at, updated_at)
                    VALUES
                        (:plan_id, :patient_id, 1, 1, 'manual', false,
                         :updated_by, :clinic_id,
                         :show_today, :show_rest_days, :phase_unlock_mode,
                         :require_doctor_approval, :auto_lock_on_red_flag,
                         :is_locked, :now, :now)
                    """
                ),
                {
                    "plan_id": plan_id,
                    "patient_id": patient_id,
                    "updated_by": doctor_id,
                    "clinic_id": clinic_id,
                    "now": now,
                    **switches,
                },
            )

            # AN APPROVED FLAG IS NOT AN APPROVAL OF ANYTHING.
            #
            # For a three-layer artifact the doctor's yes is about a specific
            # signed artifact, and until now nothing carried that fact past this
            # point: delivery saw only `status = 'approved'`. Recorded here, in
            # the same transaction as the rows it describes, so the approval and
            # the thing approved cannot commit separately.
            candidate = candidate_safety_block(result_json)
            if candidate is not None:
                self._record_delivery_approval(
                    plan_id=plan_id,
                    patient_id=patient_id,
                    clinic_id=clinic_id,
                    doctor_id=approved_by_id,
                    approved_at=now,
                    result_json=result_json,
                    candidate=candidate,
                )

            # Daily tasks are materialized at DELIVER, not approve — an
            # approved-but-undelivered plan is invisible and must not seed the
            # patient's task feed.
            self._finish_write()
            return PlanWriteResult(
                plan_id=plan_id,
                patient_id=patient_id,
                phase_count=len(phases),
                exercise_count=exercise_count,
                medication_count=medication_count,
                daily_task_count=0,
                # Report the value that was actually inserted, read back from the
                # same local used in the INSERT above -- not re-derived, so the
                # report cannot drift from the write it describes.
                output_language=output_language,
            )
        except Exception as exc:
            self._db.rollback()
            if isinstance(exc, SignedArtifactMismatch):
                # The job and clinic locate the record; no plan content is logged.
                logger.error(
                    "approval_refused_signed_artifact_mismatch job_id=%s clinic_id=%s",
                    job_id,
                    clinic_id,
                )
            raise

    def _persisted_phases(self, *, plan_id: int, clinic_id: int) -> list[dict[str, Any]]:
        """The plan as the database now holds it — the thing the patient gets.

        Read from `rehab_phases` and `plan_exercises` rather than from
        `ai_raw_response`, because these rows are what `daily_tasks` and the
        patient's plan view are built from. Signing this means a change to an
        exercise, a dose or a phase gate between approval and delivery is
        detected, whichever path made it.

        Ordering is fixed (phase_number, sort_order, id) so the same content
        always produces the same signature.
        """
        phase_rows = self._db.execute(
            text(
                """
                SELECT phase_number, phase_name, expected_duration_days,
                       entry_criteria, exit_criteria, regression_criteria
                  FROM rehab_phases
                 WHERE plan_id = :plan_id AND clinic_id = :clinic_id
                 ORDER BY phase_number, id
                """
            ),
            {"plan_id": plan_id, "clinic_id": clinic_id},
        ).fetchall()
        exercise_rows = self._db.execute(
            text(
                """
                SELECT phase_number, exercise_name, exercise_id, sets, reps,
                       duration_minutes, hold_seconds, stop_if_pain_exceeds,
                       frequency, days_per_week, video_url, video_source,
                       exercise_description, precautions, contraindications
                  FROM plan_exercises
                 WHERE plan_id = :plan_id AND clinic_id = :clinic_id
                 ORDER BY phase_number, sort_order, id
                """
            ),
            {"plan_id": plan_id, "clinic_id": clinic_id},
        ).fetchall()
        by_phase: dict[int, list[dict[str, Any]]] = {}
        for row in exercise_rows:
            by_phase.setdefault(int(row[0]), []).append(
                {
                    "name": row[1],
                    "exercise_id": row[2],
                    "sets": row[3],
                    "reps": row[4],
                    "duration_minutes": row[5],
                    "hold_seconds": row[6],
                    "stop_if_pain_exceeds": row[7],
                    "frequency": row[8],
                    "days_per_week": row[9],
                    "video_url": row[10],
                    "video_source": row[11],
                    "instructions": row[12],
                    "precautions": row[13],
                    "contraindications": row[14],
                }
            )
        return [
            {
                "phase_number": int(row[0]),
                "phase_name": row[1],
                "expected_duration_days": row[2],
                "entry_criteria": row[3],
                # The two gates `phase_progression` reads to decide whether a
                # patient advances or is stepped back. They are part of what was
                # approved, so a change to either invalidates the approval.
                "progression_criteria": row[4],
                "regression_criteria": row[5],
                "exercises": by_phase.get(int(row[0]), []),
            }
            for row in phase_rows
        ]

    def _record_delivery_approval(
        self,
        *,
        plan_id: int,
        patient_id: int,
        clinic_id: int,
        doctor_id: int,
        approved_at: datetime,
        result_json: dict[str, Any],
        candidate: dict[str, Any],
    ) -> None:
        """Bind this approval to this artifact, this patient and this doctor.

        Persisting the plan is not the same as approving it. Before this, a
        candidate plan reached `_mark_delivered_sync` carrying nothing that said
        WHICH artifact a doctor had said yes to, so the only delivery gate was
        `status = 'approved'` on the row — a flag, not an approval OF something.

        Inside the approve transaction, the approval record is written, naming
        the content signature the server computed over the rows it just wrote,
        the patient the plan is bound to, and the doctor who approved it — plus
        the media questions the pipeline asked and the answers the approved plan
        carries.
        """
        bindings = candidate.get("media_bindings") or []
        subject = {"patient_id": int(patient_id), "clinic_id": int(clinic_id)}
        view = delivery_view(
            subject=subject,
            media_bindings=bindings,
            phases=self._persisted_phases(plan_id=plan_id, clinic_id=clinic_id),
            verdict=str(result_json.get("verdict") or ""),
        )
        from app.features.plan_generation.application.candidate_pipeline import (
            artifact_signature,
        )

        signature = artifact_signature(view)
        block = {
            "pipeline": CANDIDATE_PIPELINE,
            "content_signature": signature,
            "subject": subject,
            "approved_by": int(doctor_id),
            "approved_at": approved_at.isoformat(),
            "media_bindings": [b for b in bindings if isinstance(b, dict)],
            "media_confirmations": media_confirmations_from_plan(result_json, bindings),
            "verdict": str(result_json.get("verdict") or ""),
            # THE ARTIFACT THE PIPELINE SIGNED, RECOMPUTED. It is persisted once in
            # the server-owned __meta; a tampered one refuses this approval.
            "pipeline_artifact_signature": verified_pipeline_signature(result_json)
            or str(candidate.get("artifact_signature") or ""),
            "policy_version": candidate.get("policy_version"),
            "policy_hash": candidate.get("policy_hash"),
        }
        self._db.execute(
            text(
                """
                UPDATE rehab_plans
                   SET ai_raw_response = :raw, updated_at = :now
                 WHERE id = :plan_id AND clinic_id = :clinic_id
                """
            ),
            {
                "raw": _json_dumps(
                    {**_without_artifact(result_json), DELIVERY_APPROVAL_KEY: block}
                ),
                "plan_id": plan_id,
                "clinic_id": clinic_id,
                "now": approved_at,
            },
        )

    def _refuse_undelivered_candidate(
        self,
        *,
        plan_id: int,
        patient_id: int,
        clinic_id: int,
        ai_raw: dict[str, Any],
    ) -> None:
        """Ask `candidate_delivery` whether this artifact may reach the patient.

        ASK, rather than re-implement. Every rule here already exists and is
        already tested in `candidate_delivery.may_deliver`: only an APPROVED
        artifact is deliverable, the approval must name the signature of the
        artifact being delivered, the artifact must match that signature when it
        is recomputed, the approval may not be carried from one patient to
        another, and a media question the doctor was asked must be answered. A
        second copy of those rules here would be a second place for them to drift
        from the ones the pipeline's own tests pin.

        Silent for an incumbent plan and for any plan approved before this record
        existed: no approval block means the caller is not a candidate artifact,
        and this must not retroactively make old plans undeliverable.
        """
        block = ai_raw.get(DELIVERY_APPROVAL_KEY)
        if not isinstance(block, dict):
            return

        from app.features.plan_generation.application.candidate_delivery import (
            DoctorApproval,
            may_deliver,
        )
        signature = str(block.get("content_signature") or "")
        view = delivery_view(
            subject=block.get("subject") or {},
            media_bindings=block.get("media_bindings") or [],
            # REBUILT FROM THE ROWS AS THEY ARE NOW, not from the block. Reading
            # the content back out of the record that signs it would compare a
            # value with itself and prove nothing.
            phases=self._persisted_phases(plan_id=plan_id, clinic_id=clinic_id),
            verdict=str(block.get("verdict") or ""),
            signature=signature,
            approval_state="APPROVED",
            approved_by=block.get("approved_by"),
            approved_at=block.get("approved_at"),
            # An approval recorded before 2026-10-01 signed its compiled
            # home-monitoring rules too; they are read back verbatim so that
            # signature verifies. Nothing acts on them.
            legacy_signed_rules=(block.get("monitoring") or []) if "monitoring" in block else None,
        )
        approval = DoctorApproval(
            doctor_id=int(block.get("approved_by") or 0),
            artifact_signature=signature,
            approved_at=str(block.get("approved_at") or ""),
            media_confirmations=dict(block.get("media_confirmations") or {}),
        )
        decision = may_deliver(
            view,
            approval,
            # The patient THIS ROW is for, read from the row being delivered —
            # not from the block, which is the thing being checked.
            subject={"patient_id": int(patient_id), "clinic_id": int(clinic_id)},
        )
        if not decision.permitted:
            raise ValueError(f"Plan {plan_id} may not be delivered: " + "; ".join(decision.reasons))

    def _resolve_patient_id(self, *, job_id: str, clinic_id: int) -> int:
        row = self._db.execute(
            text(
                """
                SELECT patient_id FROM plan_generation_jobs
                WHERE id = :id AND clinic_id = :clinic_id
                """
            ),
            {"id": job_id, "clinic_id": clinic_id},
        ).first()
        if row is None or row[0] is None:
            raise ValueError(f"Job {job_id} has no patient_id")
        return int(row[0])

    def _resolve_output_language(self, *, job_id: str) -> str:
        # `request_payload` is `EncryptedJSON` (Fernet ciphertext at the DB
        # layer). Decryption only happens when SQLAlchemy reads through the
        # ORM column descriptor — `request_payload->>'output_language'` over
        # raw SQL fails with `bytea ->> unknown` after v957.
        from app.models.plan_generation_job import PlanGenerationJob

        row = (
            self._db.query(PlanGenerationJob.request_payload)
            .filter(PlanGenerationJob.id == job_id)
            .first()
        )
        if row and isinstance(row[0], dict):
            lang = row[0].get("output_language")
            if lang:
                # Canonicalize through the enum instead of slicing. The old
                # `str(lang)[:5]` was sized for the original VARCHAR(5) column;
                # migration v614 widened it to VARCHAR(10) but the slice stayed,
                # so "uz-cyrl" — the only supported code longer than 5 chars —
                # was silently stored as "uz-cy". That is not a PlanLanguage
                # member, so every exact-key localization table
                # (domain/entities.py, application/safety_check.py) missed and
                # fell back to English, and PlanLanguage.from_str("uz-cy")
                # resolves to UZ, flipping the patient's script from Cyrillic to
                # Latin. from_str also folds aliases ("uzbek_cyrillic") onto the
                # canonical code, and every enum value fits the column, so this
                # cannot overflow or truncate for any current or future language.
                return PlanLanguage.from_str(str(lang)).value
        return PlanLanguage.UZ.value

    def _media_for_exercise(
        self, result: dict, path: str, exercise_id: str, exercise: dict
    ) -> tuple[str | None, str | None, str | None]:
        """Classify the exact resource without trusting a caller's source label."""
        attached = str(exercise.get("video_url") or "").strip()
        binding = next(
            (
                item
                for item in ((result.get("__meta") or {}).get("safety") or {}).get(
                    "media_bindings", []
                )
                if isinstance(item, dict) and item.get("claim_path") == path
            ),
            {},
        )
        if attached and not confirmed_media(result, path, exercise):
            # A URL, a historical BOUND flag or a reviewed registry address is
            # not a demonstration (P3 native gateway root): only this plan's
            # Doctor-confirmed managed asset is published to the patient.
            return None, None, None
        if not attached and (
            binding.get("media_state") == "NOT_REQUIRED"
            or binding.get("accepted_without_video") is True
        ):
            # Preserve the server's reviewed absence, including an explicit
            # clinician answer. A later catalog update cannot add a video the
            # approved artifact did not contain.
            return None, None, None
        if attached:
            # The exact asset the Doctor confirmed for this exercise and
            # revision, or the approved library video bound at generation that
            # this plan approval releases (owner media rule 1). Registry
            # provenance stays in the plan's records; a plan-scoped
            # confirmation is never upgraded to catalogue media.
            from app.features.plan_generation.application.media_binding import library_binding

            if library_binding(result, path) is not None and not (
                ((result.get("__meta") or {}).get("confirmed_media") or {}).get(path)
            ):
                return attached, None, "registry"
            return attached, None, "doctor_added"
        # Approval delivers precisely the reviewed artifact; it must not add a
        # catalogue video that was absent from that artifact.
        return None, None, None

    async def review_media_authority(self, result: dict) -> dict:
        from app.features.plan_generation.infrastructure.registry_media_projection import current_registry_media_reviews
        from app.features.plan_generation.application.media_binding import project_media_authority
        return await db_in_thread(lambda: project_media_authority(result, current_registry_media_reviews(self._db, result)))

    def _prepare_media_authority(self, result: dict, *, job_id=None, doctor_id=None, clinic_id=None) -> None:
        from app.features.plan_generation.infrastructure.registry_media_projection import current_registry_media_records
        from app.features.plan_generation.application.media_binding import project_media_authority, published_media_change
        from app.core.registry_media_authority import registry_media_review
        from app.features.plan_generation.domain import JobNotApprovable
        from app.features.plan_generation.infrastructure.catalogue_candidate_admission import validate_publication
        from app.features.plan_generation.infrastructure.media_service import MediaBindingError
        try:
            validate_publication(self._db, result, job_id=job_id, doctor_id=doctor_id, clinic_id=clinic_id)
        except MediaBindingError as exc:
            from app.features.plan_generation.domain.approval_refusals import ApprovalRefusal
            raise JobNotApprovable('The demonstration association or rights changed. Reload and review it.',
                                  reason=ApprovalRefusal.MEDIA_REVIEW_CHANGED) from exc
        # One current-state read for the whole plan. Shared row locks retain
        # that review authority until the approval write transaction finishes.
        self._media_records = current_registry_media_records(self._db, result, lock=True)
        current = {eid: review for eid, row in self._media_records.items()
                   if (review := registry_media_review(row)) is not None}
        projected = project_media_authority(result, current)
        before, after = published_media_change(result, projected)
        if before != after:
            from app.features.plan_generation.domain.approval_refusals import ApprovalRefusal

            raise JobNotApprovable(
                "Video content review changed. Reload the plan and review its demonstration before approval.",
                reason=ApprovalRefusal.MEDIA_REVIEW_CHANGED,
            )

    async def block_drug_titles(self, *, plan_id: int, clinic_id: int) -> list[str]:
        return await db_in_thread(
            lambda: self._block_drug_titles_sync(plan_id=plan_id, clinic_id=clinic_id)
        )

    def _block_drug_titles_sync(self, *, plan_id: int, clinic_id: int) -> list[str]:
        import json as _json

        row = self._db.execute(
            text(
                """
                SELECT ai_raw_response
                  FROM rehab_plans
                 WHERE id = :plan_id AND clinic_id = :clinic_id
                """
            ),
            {"plan_id": plan_id, "clinic_id": clinic_id},
        ).first()
        if row is None or row[0] is None:
            return []
        raw = row[0]
        if isinstance(raw, str):
            try:
                raw = _json.loads(raw)
            except ValueError:
                return []
        if not isinstance(raw, dict):
            return []
        interactions = raw.get("drug_interactions")
        if not isinstance(interactions, list):
            return []
        titles: list[str] = []
        for di in interactions:
            if not isinstance(di, dict):
                continue
            if str(di.get("severity", "")).lower() == "block":
                title = di.get("title") or di.get("drug_name") or ""
                if title:
                    titles.append(str(title))
        return titles

    def _get_plan_ownership_sync(
        self, *, plan_id: int, clinic_id: int
    ) -> tuple[int | None, str, int, datetime | None] | None:
        """Return doctor, status, patient and delivery time, or None if absent.

        Used by the use case to separate authz (owner mismatch -> 403) from
        deliverability (status != approved -> 409). Read-only; no transaction.
        """
        row = self._db.execute(
            text(
                """
                SELECT doctor_id, status, patient_id, delivered_at
                  FROM rehab_plans
                 WHERE id = :plan_id AND clinic_id = :clinic_id
                """
            ),
            {"plan_id": plan_id, "clinic_id": clinic_id},
        ).first()
        if row is None:
            return None
        return (int(row[0]) if row[0] is not None else None, str(row[1] or ""), int(row[2]), row[3])

    def _mark_delivered_sync(self, *, plan_id: int, clinic_id: int, doctor_id: int) -> int:
        """Publish gate (Design 1). Under one transaction + advisory lock on
        (clinic, patient): supersede the prior current plan, deactivate its
        meds + drop its future pending tasks, then make THIS plan the current,
        delivered, medication-active plan with phase-1 daily_tasks. Writes a
        DoctorSignoff (best-effort) so deliver is the accountable signoff.
        """
        try:
            now = datetime.now(timezone.utc)

            # Read this plan's patient + anchor before mutating. doctor_id is
            # also kept in the WHERE below as defence-in-depth (use case already
            # authz-checked ownership).
            plan_row = self._db.execute(
                text(
                    """
                    SELECT patient_id, planned_start_date, ai_raw_response
                      FROM rehab_plans
                     WHERE id = :plan_id
                       AND clinic_id = :clinic_id
                       AND doctor_id = :doctor_id
                       AND status = 'approved'
                    """
                ),
                {"plan_id": plan_id, "clinic_id": clinic_id, "doctor_id": doctor_id},
            ).first()
            if plan_row is None:
                self._db.rollback()
                raise ValueError(f"Plan {plan_id} not deliverable (not in approved state)")
            patient_id = int(plan_row[0])
            planned_start = _parse_date(plan_row[1])
            # ONE COERCION FOR EVERY READER OF THIS VALUE.
            #
            # `ai_raw_response` is a JSON column written from raw SQL as a
            # string. psycopg2 deserializes it on read; a driver that does not
            # hands back the string, and a reader that tested `isinstance(dict)`
            # silently read nothing.
            ai_raw = _as_json_object(plan_row[2])

            # Serialize concurrent deliveries for the SAME patient — the
            # current-version flip is the real race point. Transaction-scoped.
            self._db.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
                {"lock_key": f"plan_current:{clinic_id}:{patient_id}"},
            )

            # TOCTOU re-check INSIDE the lock: the status='approved' SELECT above
            # ran before the lock, so a concurrent deliver could have already
            # published this plan. If it is no longer 'approved', bail before any
            # mutation — re-running the publish body would re-supersede, duplicate
            # daily_tasks, and write a second DoctorSignoff.
            still_approved = self._db.execute(
                text(
                    "SELECT 1 FROM rehab_plans "
                    "WHERE id = :plan_id AND clinic_id = :clinic_id AND status = 'approved'"
                ),
                {"plan_id": plan_id, "clinic_id": clinic_id},
            ).first()
            if still_approved is None:
                self._db.rollback()
                raise ValueError(f"Plan {plan_id} already delivered (concurrent deliver)")

            # THE LAST DOOR, ASKED RATHER THAN REIMPLEMENTED.
            #
            # Inside the lock and before the first mutation: a refusal here must
            # leave the patient's current plan exactly as it was.
            self._refuse_undelivered_candidate(
                plan_id=plan_id,
                patient_id=patient_id,
                clinic_id=clinic_id,
                ai_raw=ai_raw,
            )

            # Supersede the prior current plan + its medication state + future
            # pending tasks BEFORE this plan becomes current. This plan is still
            # is_current_version=false here, so the supersede does not touch it.
            self._db.execute(
                text(
                    """
                    DELETE FROM daily_tasks dt
                    USING rehab_plans rp
                    WHERE dt.plan_id = rp.id
                      AND rp.patient_id = :patient_id
                      AND rp.clinic_id = :clinic_id
                      AND rp.is_current_version = true
                      AND dt.status NOT IN ('completed', 'flagged', 'skipped')
                      AND dt.scheduled_date >= CURRENT_DATE
                    """
                ),
                {"patient_id": patient_id, "clinic_id": clinic_id},
            )
            # R2: THE REPLACED PLAN ENDS HERE, NOT ONLY ITS CURRENT FLAG.
            #
            # This UPDATE flipped `is_current_version` and left the status alone, so
            # a replaced plan stayed 'active' (or 'delivered'), and every reader that
            # chose a plan by status -- task generation, the start/complete guard --
            # re-created and executed the work this delivery had just deleted. A plan
            # in force (lifecycle.ACTIVE_STATUSES: approved, delivered, active,
            # paused) becomes EXPIRED, a TRANSITIONS target of each of those; any
            # other status (a draft, a completed or rejected plan) is already not
            # executable and keeps its own truth. Same transaction as the
            # supersession, under the same advisory lock. History stays: the row,
            # its delivered_at and its completed tasks are untouched.
            superseded = self._db.execute(
                text(
                    """
                    UPDATE rehab_plans
                       SET is_current_version = false,
                           status = CASE WHEN status IN :in_force THEN :superseded ELSE status END,
                           updated_at = :now
                     WHERE patient_id = :patient_id
                       AND clinic_id  = :clinic_id
                       AND is_current_version = true
                    RETURNING id
                    """
                ).bindparams(bindparam("in_force", expanding=True)),
                {
                    "patient_id": patient_id,
                    "clinic_id": clinic_id,
                    "now": now,
                    "in_force": sorted(s.value for s in ACTIVE_STATUSES),
                    "superseded": PlanStatus.EXPIRED.value,
                },
            )
            _superseded_ids = [int(r[0]) for r in superseded.fetchall()]
            # rowcount > 0 means a prior current plan existed → this delivery is
            # a revision (notify plan_revised), not a first delivery.
            is_revision = len(_superseded_ids) > 0

            # RECORD THE VERSION LINEAGE THIS DELIVERY ESTABLISHES.
            #
            # `parent_plan_id` had exactly one writer in the whole application
            # (`RehabPlan.create_new_version`, reachable only from the legacy
            # approval and MDT paths), so EVERY plan produced by the v2 pipeline
            # was lineage-orphaned. Anything that reasons about "the superseded
            # version of this plan" therefore had nothing to reason with, and a
            # lineage-scoped query silently matched nothing at all.
            #
            # The information was already here and was being thrown away: the
            # UPDATE above knows exactly which plan this one supersedes. It is
            # now returned and recorded, which is what makes "version" a real
            # relation for v2 plans rather than a column that is always NULL.
            #
            # Only ONE plan can be current per (patient, clinic) -- the partial
            # unique index `uq_rehab_plans_one_current_per_patient_clinic`
            # guarantees it -- so there is exactly one parent, and taking the
            # first id is not an arbitrary choice among several.
            if _superseded_ids:
                self._db.execute(
                    text(
                        """
                        UPDATE rehab_plans
                           SET parent_plan_id = :parent, updated_at = :now
                         WHERE id = :plan_id
                           AND clinic_id = :clinic_id
                           AND parent_plan_id IS NULL
                        """
                    ),
                    {
                        "parent": _superseded_ids[0],
                        "plan_id": plan_id,
                        "clinic_id": clinic_id,
                        "now": now,
                    },
                )
            # Medication reconciliation gate: do NOT deactivate the patient's
            # reconciled active medications here. The prior behavior wiped the
            # whole active list and rebuilt it from the new plan's AI medication
            # schedule — an unreconciled wholesale replacement that could silently
            # drop a drug the patient actually depends on. Instead, only clear the
            # stale *pending* AI suggestions from the superseded plan (never acted
            # on, never active); the doctor's reconciled record is preserved and
            # is reconciled against the new plan's pending suggestions.
            self._db.execute(
                text(
                    """
                    DELETE FROM patient_medications
                     WHERE patient_id = :patient_id
                       AND clinic_id  = :clinic_id
                       AND source = 'ai_plan'
                       AND reconciliation_status = 'pending'
                    """
                ),
                {"patient_id": patient_id, "clinic_id": clinic_id},
            )

            # Make THIS plan current + delivered.
            self._db.execute(
                text(
                    """
                    UPDATE rehab_plans
                       SET status = 'delivered',
                           is_current_version = true,
                           delivered_at = :now,
                           updated_at = :now
                     WHERE id = :plan_id
                       AND clinic_id = :clinic_id
                    """
                ),
                {"plan_id": plan_id, "clinic_id": clinic_id, "now": now},
            )

            # patient_medications has no plan_id, so it is built at delivery from
            # this plan's AI medication list — but as PENDING reconciliation rows
            # (inactive), never auto-activated. A doctor must reconcile each one
            # before it becomes an active, reminder-firing, safety-bearing fact.
            self._create_patient_medications(
                patient_id=patient_id,
                clinic_id=clinic_id,
                doctor_id=doctor_id,
                ai_raw=ai_raw,
                now=now,
            )

            # Phase-1 daily_tasks, re-derived from the rows written at approve.
            self._materialize_phase1_tasks_from_db(
                plan_id=plan_id,
                patient_id=patient_id,
                clinic_id=clinic_id,
                anchor=planned_start or now.date(),
                now=now,
            )

            # One delivery lifecycle per (plan, patient), held by the database
            # (uq_plan_delivery_confirmation_plan_patient, v1211). Insert-if-
            # absent on that key, atomically: a select-then-insert let a second
            # writer add a second row that readers then picked by heap order.
            self._db.execute(
                text(
                    """
                    INSERT INTO plan_delivery_confirmation
                        (plan_id, patient_id, delivered_at, clinic_id,
                         created_at)
                    VALUES (:plan_id, :patient_id, :now, :clinic_id, :now)
                    ON CONFLICT (plan_id, patient_id) DO NOTHING
                    """
                ),
                {
                    "plan_id": plan_id,
                    "patient_id": patient_id,
                    "clinic_id": clinic_id,
                    "now": now,
                },
            )

            # A delivered plan is the first patient-visible care-plan event and
            # therefore the deterministic point at which community
            # responsibility must be materialized. The resolver performs no
            # geographic inference: exact region + one active serving
            # organization creates the assignment; missing/ambiguous data writes
            # a fail-closed audit event and exposes no territorial record. It
            # shares this transaction so delivery and its chain of custody cannot
            # diverge after a partial commit.
            from app.services.territorial_assignment import (
                ensure_assignment_for_delivered_plan,
            )

            territorial = ensure_assignment_for_delivered_plan(
                self._db,
                patient_id=patient_id,
                actor_user_id=doctor_id,
                now=now,
            )
            if territorial.status not in {"created", "existing"}:
                logger.warning(
                    "territorial_assignment_unresolved patient=%s plan=%s status=%s",
                    patient_id,
                    plan_id,
                    territorial.status,
                )

            # Accountable signoff at the moment of publication. Best-effort: the
            # signoff FK targets evidence_ledger (a best-effort audit row), so a
            # missing/ambiguous ledger entry must NOT brick delivery — the
            # safety gate is status/is_current_version, not the audit row.
            self._write_signoff_best_effort(
                plan_id=plan_id,
                patient_id=patient_id,
                doctor_id=doctor_id,
                ai_raw=ai_raw,
            )

            # THE PATIENT'S NOTICE COMMITS WITH THE DELIVERY (H2-2.4). It was
            # sent by the route after this commit, in its own commit whose
            # failure was swallowed, and skipped on every replay: a stop
            # between the two delivered the plan with no notice and no path
            # left to send one. Staged here, the plan is delivered and noticed
            # together or not at all.
            self._stage_delivery_notices(
                plan_id=plan_id, patient_id=patient_id, is_revision=is_revision, ai_raw=ai_raw
            )

            self._finish_write()
            return patient_id, is_revision
        except Exception:
            self._db.rollback()
            raise

    def _stage_delivery_notices(
        self, *, plan_id: int, patient_id: int, is_revision: bool, ai_raw: Any
    ) -> None:
        """Stage the delivery notices in the caller's transaction (no commit).

        First delivery -> plan_delivered; superseding a current plan ->
        plan_revised; a Block-severity drug interaction in this plan ->
        drug_interaction_warning. template_key localizes at read. The router
        isolates a rejected notice write in a savepoint, so a notice can never
        undo the delivery; it is written in the same commit as the delivery.
        """
        from app.services.notification_router import notify

        event = "plan_revised" if is_revision else "plan_delivered"
        notify(
            self._db,
            event,
            own_transaction=False,
            patient_id=patient_id,
            template_key=event,
            template_params={},
            reference_type="rehab_plan",
            reference_id=plan_id,
        )
        interactions = ai_raw.get("drug_interactions") if isinstance(ai_raw, dict) else None
        titles = [
            str(row.get("title") or row.get("drug_name"))
            for row in interactions or []
            if isinstance(row, dict)
            and str(row.get("severity", "")).lower() == "block"
            and (row.get("title") or row.get("drug_name"))
        ]
        if titles:
            notify(
                self._db,
                "drug_interaction_warning",
                own_transaction=False,
                patient_id=patient_id,
                template_key="drug_interaction_warning",
                template_params={"drugs": "; ".join(titles[:5])},
                reference_type="rehab_plan",
                reference_id=plan_id,
            )

    def _create_patient_medications(
        self,
        *,
        patient_id: int,
        clinic_id: int,
        doctor_id: int,
        ai_raw: Any,
        now: datetime,
    ) -> None:
        """Propose the plan's AI medications into patient_medications as
        PENDING reconciliation rows (inactive), NOT active facts.

        Medication reconciliation gate: `is_active` drives medication
        reminders, and the next generation reads the chart through the
        Patient360 snapshot, which leaves out this system's own unreconciled
        proposals (source='ai_plan', reconciliation_status != 'reconciled';
        patient_context_snapshot.assemble_patient360_snapshot). An AI-proposed
        medication therefore lands pending + inactive and is reconciled by a
        doctor before it can go active or reach the next plan.

        Dedup: a drug the patient already has as an ACTIVE (doctor-reconciled)
        medication — e.g. set explicitly via the medication-schedule bulk editor
        during plan review — is NOT re-proposed, so delivery never creates
        pending duplicates of an already-reconciled drug."""
        import json as _json

        raw = ai_raw
        if isinstance(raw, str):
            try:
                raw = _json.loads(raw)
            except ValueError:
                return
        if not isinstance(raw, dict):
            return
        meds = raw.get("medication_schedule") or []

        # Normalized names of the patient's already-active medications, so an
        # AI proposal for a drug the doctor already reconciled is skipped rather
        # than duplicated as a pending row. drug_name is encrypted at rest, so
        # this compares in Python over the (small) active set.
        active_names = {
            (r.drug_name or "").strip().casefold()
            for r in self._db.query(PatientMedication)
            .filter(
                PatientMedication.patient_id == patient_id,
                PatientMedication.clinic_id == clinic_id,
                PatientMedication.is_active.is_(True),
            )
            .all()
        }

        for med in meds:
            if not isinstance(med, dict):
                continue
            drug_name = (med.get("medication") or "").strip()
            if not drug_name:
                continue
            if drug_name.casefold() in active_names:
                # Already an active, doctor-reconciled medication — do not
                # duplicate it as a pending proposal.
                continue
            dose = med.get("dose") or ""
            instructions = med.get("instructions") or ""
            frequency = med.get("frequency") or med.get("time") or ""
            raw_slots = med.get("dose_times") if isinstance(med.get("dose_times"), list) else None
            # Retain the COMPLETE scalar expression. Extracting only a clock
            # would discard a meal/conditional qualifier before validation.
            if raw_slots is None and med.get("time"):
                raw_slots = punctuated_clock_list(med["time"]) or [med["time"]]
            # The author's structured timing (B2B, NEW-prescription-time): the
            # daily count the clocks must agree with is a number, never a word
            # read out of the frequency label.
            timing = structured_timing(med)
            resolved_slots = structured_dose_times(
                raw_slots, frequency, doses_per_day=timing.doses_per_day
            )
            # The canonical row must retain every reviewed timing expression,
            # not only the plan's raw JSON. Notes are encrypted at rest. A
            # narrative/mixed schedule stays pending with no fabricated or
            # partial reminder slots until a clinician configures exact clocks.
            source_timing = {
                key: med[key]
                for key in (
                    "time", "dose_times", "frequency", "duration", "instructions", "notes",
                    *TIMING_FIELDS,
                )
                if key in med
            }
            preserved_notes = _json.dumps(source_timing, ensure_ascii=False)
            if not resolved_slots:
                preserved_notes = (
                    "Clock schedule requires clinician configuration.\n" + preserved_notes
                )
            # Dates are inclusive in medication_active_on: a seven-day course
            # covers offsets0..6, not0..7. Unprojectable duration stays NULL and
            # its preserved source requires configuration before reminders.
            # Reconciliation moves this creation-anchored window intact unless
            # the doctor supplied explicit dates.
            # Clinic calendar days: the columns are DATE (register DD-1).
            med_start_date, med_end_date = proposed_course_window(
                now,
                timing.course_days
                if timing.course_days is not None
                else None if timing.open_course
                else parse_course_duration_days(med.get("duration")),
            )
            pm = PatientMedication(
                patient_id=patient_id,
                clinic_id=clinic_id,
                entered_by=doctor_id,
                drug_name=drug_name,
                medication_name=drug_name,
                dose=dose,
                frequency=frequency or None,
                intended_indication=instructions if instructions else None,
                dose_times=resolved_slots,
                notes=preserved_notes,
                schedule_source_json={"version": 1, "source": source_timing, "configurations": []},
                # Medication reconciliation gate: an AI-proposed medication is
                # NOT an active fact. It lands pending + inactive so it neither
                # fires reminders nor reaches the next plan's Patient360
                # snapshot until a doctor reconciles it. Attributed
                # to source='ai_plan' (NOT the doctor) until confirmed.
                is_active=False,
                source="ai_plan",
                reconciliation_status="pending",
                start_date=med_start_date,
                end_date=med_end_date,
            )
            self._db.add(pm)

    def _materialize_phase1_tasks_from_db(
        self,
        *,
        plan_id: int,
        patient_id: int,
        clinic_id: int,
        anchor: date,
        now: datetime,
    ) -> int:
        """Generate phase-1 daily_tasks from the plan_exercises + rehab_phases
        rows already written at approve. Re-derives instead of re-parsing
        ai_raw_response so the source of truth stays the persisted plan tree."""
        duration_row = self._db.execute(
            text(
                """
                SELECT expected_duration_days
                  FROM rehab_phases
                 WHERE plan_id = :plan_id
                   AND clinic_id = :clinic_id
                   AND phase_number = 1
                 ORDER BY id
                 LIMIT 1
                """
            ),
            {"plan_id": plan_id, "clinic_id": clinic_id},
        ).first()
        # A missing phase duration is missing clinical prescription data, not
        # permission to invent a two-week course.  Abort the delivery
        # transaction so the doctor can complete the plan instead of silently
        # publishing a schedule the plan never prescribed.
        if not duration_row or duration_row[0] is None:
            raise ValueError("phase 1 duration is required before delivery")
        phase1_days = int(duration_row[0])
        if phase1_days < 1:
            raise ValueError("phase 1 duration must be at least one day")

        exercises = self._db.execute(
            text(
                """
                SELECT id, exercise_name, sets, reps, duration_minutes,
                       days_per_week, frequency,
                       hold_seconds, precautions, stop_if_pain_exceeds,
                       exercise_description, contraindications
                  FROM plan_exercises
                 WHERE plan_id = :plan_id
                   AND clinic_id = :clinic_id
                   AND phase_number = 1
                 ORDER BY id
                """
            ),
            {"plan_id": plan_id, "clinic_id": clinic_id},
        ).fetchall()
        if not exercises:
            return 0
        # An unstated cadence is missing prescription data, not permission to
        # schedule daily or to read one out of the localized `frequency` label
        # (SPEC-X8). Refused before any task is written, like the phase length.
        if any(resolve_days_per_week(ex[5]) is None for ex in exercises):
            raise ValueError(CADENCE_NOT_STATED)

        days = max(1, min(phase1_days, 28))
        count = 0
        for d in range(days):
            scheduled = anchor + timedelta(days=d)
            for ex in exercises:
                # Honor the exercise's stated schedule (structured days_per_week)
                # — previously every phase-1 exercise was materialized for EVERY
                # day regardless of frequency, silently over-dosing
                # weekly-prescribed exercises.
                if not runs_on(ex[5], scheduled.weekday()):
                    continue
                # THE APPROVED SAFETY DETAIL MUST TRAVEL WITH THE TASK.
                #
                # `plan_slicer` builds the patient's Today payload from THIS row
                # and reads `prescribed_hold_seconds`, `precautions` and
                # `stop_if_pain_exceeds` off it. The INSERT wrote none of them,
                # so every one was NULL: an isometric hold reached the patient
                # with no hold time, and the doctor-approved pain stop-rule --
                # the one instruction that tells a patient when to STOP -- was
                # absent from the surface the patient actually uses.
                #
                # The comments that explain this live OUTSIDE the SQL: an inline
                # `--` inside a text() block is a hazard, and one here silently
                # truncated the column list on first attempt.
                self._db.execute(
                    text(
                        """
                        INSERT INTO daily_tasks
                            (patient_id, clinic_id, plan_id, plan_exercise_id,
                             scheduled_date, exercise_name, status,
                             prescribed_sets, prescribed_reps,
                             prescribed_duration_minutes,
                             prescribed_hold_seconds, precautions,
                             stop_if_pain_exceeds, exercise_description,
                             contraindications,
                             created_at, updated_at)
                        VALUES
                            (:patient_id, :clinic_id, :plan_id, :plan_exercise_id,
                             :scheduled_date, :exercise_name, 'pending',
                             :sets, :reps, :duration,
                             :hold_seconds, :precautions, :stop_if_pain_exceeds,
                             :exercise_description, :contraindications,
                             :now, :now)
                        """
                    ),
                    {
                        "hold_seconds": ex[7],
                        "precautions": ex[8],
                        "stop_if_pain_exceeds": ex[9],
                        # THE PATIENT'S FIRST 28 DAYS HAD NO INSTRUCTIONS.
                        #
                        # `plan_slicer._serialize_task` renders the exercise card
                        # from `task.exercise_description`, and this INSERT never
                        # wrote it -- so every task this writer creates (phase 1,
                        # up to 28 days) showed the patient an exercise name and
                        # nothing telling them how to perform it. From day 29 the
                        # ongoing scheduler DOES write it, so the same exercise on
                        # the same plan silently gained instructions partway
                        # through. An exercise with no video is a complete
                        # prescription in this system, and for those this text is
                        # the only thing the patient has.
                        "exercise_description": ex[10],
                        # Static clinical text, same as precautions. The ongoing
                        # scheduler has always written it; this writer did not,
                        # so the same exercise carried contraindications from day
                        # 29 and none before it.
                        "contraindications": ex[11],
                        # `exercise_video_url` / `exercise_thumbnail_url` are
                        # deliberately NOT snapshotted here. A copied URL goes
                        # stale when the doctor replaces the media, and it loses
                        # the storage SAS -- the exact failure just corrected on
                        # the patient-exercises path, where a raw registry URL
                        # copied onto a plan row bypassed the token. Media must
                        # be resolved at READ time from provenance, not frozen
                        # into a task row for up to 28 days.
                        "patient_id": patient_id,
                        "clinic_id": clinic_id,
                        "plan_id": plan_id,
                        "plan_exercise_id": int(ex[0]),
                        "scheduled_date": scheduled,
                        "exercise_name": ex[1] or "",
                        # Preserve the reviewed prescription exactly.  A
                        # duration-based exercise legitimately has no sets or
                        # reps; filling 3x10 here changes the clinical order.
                        "sets": ex[2],
                        "reps": ex[3],
                        "duration": ex[4],
                        "now": now,
                    },
                )
                count += 1
        return count

    def _write_signoff_best_effort(
        self,
        *,
        plan_id: int,
        patient_id: int,
        doctor_id: int,
        ai_raw: Any,
    ) -> None:
        """Record an APPROVE DoctorSignoff at delivery. Best-effort: a missing
        evidence_ledger entry (the FK target, itself best-effort) must not block
        publication. Adds to the session without committing — the caller's final
        commit flushes it atomically with the delivery."""
        import json as _json

        from app.services.rehab.doctor_signoff_service import create_signoff

        ledger = self._resolve_ledger_row(plan_id=plan_id, patient_id=patient_id, ai_raw=ai_raw)
        if ledger is None:
            logger.warning("deliver_signoff_skipped no_ledger plan_id=%s", plan_id)
            return
        ledger_uuid, pack_ids = ledger

        plan_json: dict[str, Any] = {}
        if isinstance(ai_raw, dict):
            plan_json = ai_raw
        elif isinstance(ai_raw, str):
            try:
                parsed = _json.loads(ai_raw)
                if isinstance(parsed, dict):
                    plan_json = parsed
            except ValueError:
                plan_json = {}

        try:
            create_signoff(
                db=self._db,
                plan_id=ledger_uuid,
                doctor_user_id=doctor_id,
                action="APPROVE",
                # THE SAME OBJECT THE LEDGER SIGNED (C7-4): the approved plan's
                # body and the ledger row's own pack ids. Hashing the whole
                # ai_raw_response (envelope, blanked copies) could never equal
                # evidence_ledger.plan_hash; now an unedited approval does and
                # an edited one does not.
                plan_json=signed_object(plan_json, pack_ids),
            )
        except Exception:
            logger.exception("deliver_signoff_create_failed plan_id=%s", plan_id)

    def _resolve_ledger_plan_id(self, *, plan_id: int, patient_id: int, ai_raw: Any = None):
        """The evidence_ledger row of THIS plan's generation, or None (OM-27, C7-4).

        The job result names its ledger row (`__meta.evidence_ledger_id`, written
        by the worker with the ledger) and the plan row stores that result. The
        previous lookup took the patient's NEWEST ledger row generated before
        the plan was created + 30 minutes, which attached the sign-off to another
        generation's evidence in 16 of 20 replayed deliveries. A plan whose
        result names no ledger row, or names one of another patient, signs off
        nothing: an audit record attached to the wrong evidence is worse than
        none, and the sign-off is best-effort by design.
        """
        ledger = self._resolve_ledger_row(plan_id=plan_id, patient_id=patient_id, ai_raw=ai_raw)
        return ledger[0] if ledger else None

    def _resolve_ledger_row(self, *, plan_id: int, patient_id: int, ai_raw: Any = None):
        """(plan_id, guideline_pack_ids) of the plan's own ledger row, or None."""
        meta = _as_json_object(ai_raw).get("__meta") if ai_raw is not None else None
        named = meta.get("evidence_ledger_id") if isinstance(meta, dict) else None
        if not named:
            return None
        row = self._db.execute(
            text(
                "SELECT plan_id, guideline_pack_ids FROM evidence_ledger "
                "WHERE CAST(plan_id AS TEXT) = :named AND patient_id = :patient_id"
            ),
            {"named": str(named), "patient_id": patient_id},
        ).first()
        if not row:
            return None
        packs = row[1]
        if isinstance(packs, str):  # a JSON-text column (SQLite); PostgreSQL returns a list
            try:
                packs = json.loads(packs)
            except ValueError:
                packs = []
        return row[0], [str(p) for p in (packs or [])]


# The display switches of a plan_visibility_rules row an engine write states.
VISIBILITY_SWITCHES: tuple[str, ...] = (
    "show_today",
    "show_rest_days",
    "phase_unlock_mode",
    "require_doctor_approval",
    "auto_lock_on_red_flag",
    "is_locked",
)


def _visibility_switch_defaults() -> dict[str, Any]:
    """The model's declared default for each display switch (PlanVisibilityRule)."""
    from app.models.plan_visibility import PlanVisibilityRule

    columns = PlanVisibilityRule.__table__.c
    return {name: columns[name].default.arg for name in VISIBILITY_SWITCHES}


def _parse_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _coerce_int(value: Any, *, default: int | None = None) -> int | None:
    """Coerce an LLM/legacy-shaped value to int at the write boundary.

    Pre-v2 job results stored duration / phase_number as free text
    ("6 weeks", "6-8", "~6"); a bare `int(...)` raised ValueError and 500'd
    the approve write. Tolerates ints, int-like floats, and strings carrying
    a leading integer. Returns `default` when no integer can be recovered.
    """
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        m = re.search(r"-?\d+", value)
        if m:
            return int(m.group())
    return default


def _norm_prov_name(name: Any) -> str:
    """Whitespace/case-normalized exercise name for provenance matching."""
    return " ".join(str(name or "").split()).strip().lower()


def _build_provenance_resolver(result_json: dict[str, Any]) -> Callable[[Any, int, dict], str]:
    """Build the per-exercise registry-id resolver from the __meta sidecar.

    ROOT of the edit-desync bug: `exercise_provenance()` stores the registry
    exercise_id keyed by (phase_number, INDEX) at generation time, because
    `to_api_dict()` strips exercise_id from the public phases. A doctor EDIT in the
    composer (delete or reorder an exercise) shifts the surviving exercises'
    indices, but the sidecar keeps the ORIGINAL indices — so an index-only lookup
    binds each surviving exercise to the WRONG original id (a wrong persisted
    exercise_id and, for an exercise with no backfilled video, a wrong registry
    video).

    The edit boundary now rebinds sidecar positions using the complete exercise
    fingerprint. Prefer that position when its name also matches: two exercises
    can share a display name yet have distinct registry identities and doses.
    Rebound sidecars explicitly mark their positions authoritative; a hole is
    unresolved identity, never a reason to borrow a surviving row's name.
    Named legacy sidecars with stale positions resolve only by a unique name.
    Consume each entry once across both paths; a renamed movement must never
    borrow the old position's named identity. Nameless legacy entries retain
    their original positional contract.
    """
    by_name: dict[tuple[Any, str], list[int]] = {}
    by_index: dict[tuple[Any, int], int] = {}
    entries: list[tuple[str, str]] = []
    consumed: set[int] = set()
    authoritative_positions = (result_json.get("__meta") or {}).get(
        "exercise_provenance_binding"
    ) == "authoritative_positions_v1"
    for _p in (result_json.get("__meta") or {}).get("exercise_provenance") or []:
        if not isinstance(_p, dict) or not _p.get("exercise_id"):
            continue
        eid = str(_p["exercise_id"])
        nm = _norm_prov_name(_p.get("name"))
        entry_id = len(entries)
        entries.append((eid, nm))
        by_index[(_p.get("phase_number"), _p.get("index"))] = entry_id
        if nm:
            by_name.setdefault((_p.get("phase_number"), nm), []).append(entry_id)

    def _resolve(phase_number: Any, ex_index: int, exercise: dict) -> str:
        nm = _norm_prov_name(exercise.get("name"))
        indexed = by_index.get((phase_number, ex_index))
        if indexed is not None and indexed not in consumed:
            eid, named = entries[indexed]
            if not named or named == nm:
                consumed.add(indexed)
                return eid[:100]
        if authoritative_positions:
            return ""
        named_candidates = by_name.get((phase_number, nm), [])
        for candidate in named_candidates if len(named_candidates) == 1 else []:
            if candidate not in consumed:
                consumed.add(candidate)
                return entries[candidate][0][:100]
        return str(exercise.get("exercise_id") or "")[:100]

    return _resolve


def _phase_days(phase: dict[str, Any]) -> int | None:
    """The phase length the schedule is built from.

    The author states it as a number (`duration_days`). Prose is the fallback,
    for artifacts written before that contract existed: recovering a quantity by
    parsing four languages of free text is how an Uzbek-Cyrillic plan that said
    "1–3-ҳафталар" arrived at the delivery gate with a NULL length and was
    refused after the doctor had reviewed it (job 66dccc40, 2026-09-07).
    """
    stated = phase.get("duration_days")
    if isinstance(stated, bool):
        stated = None
    if isinstance(stated, (int, float)) and 0 < int(stated) <= 2_147_483_647:
        return int(stated)
    return _parse_phase_days(str(phase.get("duration") or ""))


def _parse_phase_days(duration: str) -> int | None:
    """Exact multilingual length/ordinal span, or missing clinical timing.

    Unknown stays NULL in the typed row, with original text in ai_raw_response.
    Activation already refuses a phase1 duration it cannot safely schedule.
    """
    return exact_duration_days(duration, ordinal_span=True)


# The plan's own language, never English in a ru/uz plan (P2-T16). A candidate
# result cannot reach the writer with a blank diagnosis (approval refuses it);
# this names an incumbent one whose model left it empty.
_UNNAMED_PLAN = {
    "en": "Rehabilitation Plan",
    "ru": "План реабилитации",
    "uz": "Reabilitatsiya rejasi",
    "uz-cyrl": "Реабилитация режаси",
}


def diagnosis_or_fallback(value: Any, language: str | None) -> str:
    text = str(value or "").strip()
    if text:
        return text
    return _UNNAMED_PLAN.get(PlanLanguage.from_str(language).value, _UNNAMED_PLAN["en"])


def _plan_span_en(phases: int, weeks: Any) -> str:
    return (
        f"{phases} phase{'' if phases == 1 else 's'} over "
        f"{weeks} week{'' if weeks == 1 else 's'}"
    )


# The plans list and FHIR CarePlan.description serve this line; it was an
# English template in every plan language (ledger C7-8). Russian states the
# counts as labelled numbers so no plural form is needed; Uzbek does not
# pluralise after a numeral.
_PLAN_SPAN = {
    "en": _plan_span_en,
    "ru": lambda phases, weeks: f"фаз: {phases}; недель: {weeks}",
    "uz": lambda phases, weeks: f"{phases} bosqich, {weeks} hafta",
    "uz-cyrl": lambda phases, weeks: f"{phases} босқич, {weeks} ҳафта",
}


def _short_plan_text(result_json: dict[str, Any], language: str | None = None) -> str:
    """`rehab_plans.plan_text` for an engine plan: the plan's span, in its language.

    It carries no diagnosis (E5-1 diagnosis, W6-e). `plan_text` is a plain Text
    column; the diagnosis of the same row is `rehab_plans.diagnosis`, encrypted.
    The plans list and FHIR read the diagnosis from that column.
    """
    meta = result_json.get("plan_metadata") or {}
    code = PlanLanguage.from_str(language).value if language else "en"
    weeks = meta.get("total_duration_weeks") or "?"
    phases = len(result_json.get("phases") or [])
    return _PLAN_SPAN.get(code, _plan_span_en)(phases, weeks)[:2000]


def authoring_provider(result_json: Mapping[str, Any]) -> str:
    """`rehab_plans.ai_provider`: the provider the job recorded, or "unknown".

    The INSERT wrote the literal claude_v2 for every plan while OpenAI
    authored them (LM-19). The job's own `__meta.provider` names the leaf that
    answered; `engine_version` already says 'v2'.
    """
    meta = result_json.get("__meta") if isinstance(result_json, Mapping) else None
    provider = meta.get("provider") if isinstance(meta, Mapping) else None
    return str(provider or "").strip()[:50] or "unknown"


def _json_dumps(value: dict[str, Any]) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, default=str)
