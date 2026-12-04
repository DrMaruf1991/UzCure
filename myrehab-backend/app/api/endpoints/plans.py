"""
Plans API Endpoints - FIXED
===========================
- Patient can only see their own plans
- Doctor can view assigned patient's plans
- Proper role enforcement
"""

import logging
from collections import Counter
from decimal import Decimal, InvalidOperation

logger = logging.getLogger(__name__)
from fastapi import APIRouter, Depends, HTTPException, Query, status
from app.models.user import User
from app.api.deps import get_current_user
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.api.deps import (
    require_patient,
    require_verified_doctor,
    get_user_id_as_int,
    get_current_clinic_id,
)
from app.models.patient import Patient
from app.models.rehab_plan import PATIENT_PAUSE_REASONS, RehabPlan
from app.models.plan_exercise import PlanExercise
from app.models.plan_delivery_confirmation import PlanDeliveryConfirmation
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.api.deps.plan_access import assigned_doctor_plan
from datetime import datetime, timedelta, timezone
from pydantic import BaseModel
from app.schemas.plan import (
    PlanListItem,
    ActivePlanResponse,
    PatientPlanItem,
    PlanActionResponse,
    ScheduleStatusResponse,
    DoctorConfigResponse,
    NudgesResponse,
)
from typing import Optional, List
from app.core.clinic_time import clinic_date_of
from app.core.db_thread import db_in_thread
from app.core.db_time import as_utc
from app.core.language_utils import normalize_language
from app.core.messages import get_message, MessageKey
from app.domain.plan.lifecycle import PlanStatus
from app.features.plan_generation.domain.retired_plan_fields import without_retired_plan_fields
from app.services.task_scheduler import TaskSchedulerService
from app.services.plan_activation import (
    PlanActivationRefused,
    activate_delivered_plan,
    start_date_reached,
)
from app.services.patient_plan_access import (
    current_of,
    current_version_plan_id,
    patient_readable_plans,
    require_actionable_plan,
    version_truth,
)

router = APIRouter()


def _phase_number(value) -> int | None:
    """Canonical identity for integral phase values accepted by historical writers.

    Do not extract a number from clinical prose or truncate a fractional value.
    The persisted phase column is a positive PostgreSQL integer. Booleans and
    malformed identities never authorize a phase or borrow its prescription.
    """
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    if not number.is_finite() or not 1 <= number <= 2_147_483_647:
        return None
    return int(number) if number == number.to_integral_value() else None


def _patient_visible_phases(rehab: dict, current_phase) -> list[dict]:
    phases = rehab.get("phases")
    if not isinstance(phases, list):
        return []
    numbers = [
        _phase_number(p.get("phase_number")) if isinstance(p, dict) else None for p in phases
    ]
    counts = Counter(numbers)
    current = _phase_number(current_phase)
    result = []
    for phase, number in zip(phases, numbers):
        if number is not None and counts[number] == 1 and current is not None and number <= current:
            result.append({**phase, "phase_number": number})
        else:
            title = phase.get("title") if isinstance(phase, dict) else None
            result.append(
                {
                    "phase_number": number,
                    "title": title if isinstance(title, str) and title.strip() else None,
                    "locked": True,
                }
            )
    return result


def _approved_exercise_extensions(plan, exercise, rehab: dict) -> dict:
    """Read raw-only prescription fields from this exact persisted exercise slot.

    The approval writer stores phase_number * 100 + ordinal in sort_order.
    Names alone are not identities: identically named exercises can have
    different restrictions. Legacy or inconsistent positions do not borrow
    another movement's instructions. Canonical row fields and media remain
    authoritative; this only supplies fields without dedicated columns.
    """
    if (
        not getattr(plan, "is_approved", False)
        or getattr(exercise, "plan_id", None) != plan.id
        or getattr(exercise, "clinic_id", None) not in (None, plan.clinic_id)
    ):
        return {}
    phase_number = _phase_number(getattr(exercise, "phase_number", None))
    order = getattr(exercise, "sort_order", None)
    if phase_number is None or isinstance(order, bool) or not isinstance(order, int):
        return {}
    index = order - phase_number * 100
    phases = rehab.get("phases")
    if not isinstance(phases, list):
        return {}
    matches = [
        p
        for p in phases
        if isinstance(p, dict) and _phase_number(p.get("phase_number")) == phase_number
    ]
    if len(matches) != 1:
        return {}
    entries = matches[0].get("exercises")
    if not isinstance(entries, list) or not 0 <= index < len(entries):
        return {}
    approved = entries[index]
    if not isinstance(approved, dict) or approved.get("name") != exercise.exercise_name:
        return {}
    if approved.get("exercise_id") and approved["exercise_id"] != exercise.exercise_id:
        return {}
    return {
        field: approved[field]
        for field in (
            "rest_seconds",
            "intensity",
            "laterality",
            "assistance_level",
            "weight_bearing",
            "monitoring",
            "progression",
            "regression",
            "notes",
        )
        if field in approved
    }


@router.get("/my", response_model=List[PlanListItem])
def get_my_rehab_plans(
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Get all rehab plans for the current patient.

    SECURITY:
    - Only patients can access this endpoint
    - Returns only plans belonging to the authenticated patient
    """
    user_id = get_user_id_as_int(token_data)

    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=get_message(MessageKey.PROFILE_NOT_FOUND)
        )

    # BUG-09 FIX: Filter out draft_auto/WITHHELD plans from patient view.
    # Design-1 deliver gate: patients see ONLY delivered/active/paused/completed
    # plans — never `approved` (a doctor-signed-off but not-yet-delivered draft).
    # Single source of truth = `_patient_readable_plans`, which is also what the
    # version resolver and the detail and schedule reads authorize against, so a
    # plan can never be listed by one and treated as invisible by another.
    plans = (
        _patient_readable_plans(db, patient_id=patient.id, clinic_id=clinic_id)
        .order_by(RehabPlan.created_at.desc(), RehabPlan.id.desc())
        .all()
    )

    # Derived from the rows just fetched rather than from a second query. The
    # list's filter IS the readable projection, so the current plan is by
    # definition one of these rows — and under READ COMMITTED a second
    # statement could see a delivery this one did not, producing a list that
    # omitted the very plan it named as the replacement. One statement, one
    # snapshot, and one query fewer.
    current_plan_id = _current_of(plans)
    return [
        {
            "plan_id": p.id,
            "diagnosis": p.diagnosis,
            "status": getattr(p, "status", "pending"),
            "created_at": p.created_at,
            **_version_truth(p, current_plan_id),
        }
        for p in plans
    ]


def _aware_utc(value):
    """Read an aware timestamp column (`DateTime(timezone=True)`) as UTC.

    `delivered_at` and `paused_at` are declared WITH time zone, so Postgres
    hands them back aware and only the conversion applies. The naive branch is
    reached on SQLite alone, which has no session zone and stores exactly what
    the application wrote — UTC. That is why UTC is the right naive zone HERE
    and would be wrong for a `timestamp without time zone` column, which
    `app/core/db_time.py` explains at length.

    The code this replaces did `now - value.replace(tzinfo=None)`: it forced
    the aware column value naive and subtracted it from an aware `now`, which
    Python refuses. Every patient read of a plan with a real delivery time
    raised TypeError.
    """
    return as_utc(value, timezone.utc)


# The patient-plan projection and the version decision now live in
# `app/services/patient_plan_access.py`, because the reads in
# `patient_upcoming.py` / `patient_documents.py` and every patient WRITE need
# exactly the same answer. A rule that decides authorization cannot live in one
# endpoint module and be copied into the others. Re-exported under the old
# private names so the call sites below read unchanged.
_patient_readable_plans = patient_readable_plans
_current_of = current_of
_current_version_plan_id = current_version_plan_id
_version_truth = version_truth


def _get_patient_plan_detail(
    *,
    token_data,
    db: Session,
    clinic_id: int,
    visible_statuses: tuple[str, ...],
    plan_id: int | None = None,
):
    """Build the one patient-safe plan detail contract for authorized states.

    ``plan_id`` opens a specific plan of the SAME patient: the document list
    links each plan by id, and before this "Open" on any plan document showed
    the current plan (board final round: "document identity is discarded").
    The visibility and approval rules are unchanged."""
    if plan_id is not None:
        # R2: a revision's delivery sets the plan it replaced to `expired`. Opened by
        # id from the documents list it is still served as history, as it was while
        # it kept `delivered`; the readable projection admits an expired plan only
        # when it was delivered, and `_version_truth` marks it replaced.
        visible_statuses = (*visible_statuses, PlanStatus.EXPIRED.value)
    user_id = get_user_id_as_int(token_data)

    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=get_message(MessageKey.PROFILE_NOT_FOUND)
        )

    # Approval is mandatory in every patient-visible lifecycle state.
    #
    # FLOW-012: when no plan_id is asked for, the CURRENT version wins before
    # recency. Ordering by created_at alone answered "the newest row that
    # happens to still be delivered", which is a different question — and when
    # two versions share a created_at (they are written in one transaction) it
    # answered it arbitrarily, so the bare read could serve the superseded
    # version. An explicit plan_id still opens exactly that plan; the response
    # then says which version it is.
    plan = (
        # The shared patient projection, narrowed to this route's statuses
        # (`/my/active` wants active only). It already carries the F-01
        # mandatory-approval check, so the predicate is not restated here and
        # cannot drift from the one the writes authorize against.
        _patient_readable_plans(db, patient_id=patient.id, clinic_id=clinic_id)
        .filter(
            RehabPlan.status.in_(visible_statuses),
            *([RehabPlan.id == plan_id] if plan_id is not None else []),
        )
        .order_by(
            # `.is_(True)` rather than the column, so a legacy NULL sorts as
            # "not current" instead of ahead of every real current row
            # (DESC puts NULLs first in Postgres).
            RehabPlan.is_current_version.is_(True).desc(),
            RehabPlan.created_at.desc(),
            RehabPlan.id.desc(),
        )
        .first()
    )

    if (
        not plan
        or plan.status not in visible_statuses
        or not bool(getattr(plan, "is_approved", False))
    ):
        return {"status": "no_plan", "plan": None}

    # Load exercises from plan_exercises table
    exercises = (
        db.query(PlanExercise)
        .filter(PlanExercise.plan_id == plan.id, PlanExercise.is_active == True)
        .order_by(PlanExercise.sort_order)
        .all()
    )
    # Patient sees ONLY the CURRENT phase's exercises — never the whole multi-phase
    # plan. A long plan (e.g. 8 months) exposed in full overwhelms the patient and
    # they disengage; the future phases stay server-side and surface progressively as
    # the doctor advances the phase. Legacy rows with no phase_number are shown so an
    # older plan is not blanked. (The day-by-day schedule is separately hard-capped to
    # PATIENT_MAX_VISIBLE_DAYS via the dashboard window.)
    _current_phase = getattr(plan, "current_phase_number", None) or 1
    _visible_exercises = [
        ex for ex in exercises if getattr(ex, "phase_number", None) in (None, _current_phase)
    ]
    # Exact approved raw document supplies prescription fields that do not
    # have individual columns. It is never a registry/current-library lookup.
    raw = plan.ai_raw_response or {}
    if isinstance(raw, str):
        import json as _json_raw

        try:
            raw = _json_raw.loads(raw)
        except (ValueError, TypeError):
            raw = {}
    raw = raw if isinstance(raw, dict) else {}
    # A plan approved before 2026-10-01 still stores the retired sections; the
    # patient is served none of them.
    raw = without_retired_plan_fields(raw)
    rehab = raw.get("rehabilitation_plan", raw)
    rehab = rehab if isinstance(rehab, dict) else {}
    from app.services.delivered_media_authority import plan_media_urls
    media_urls = plan_media_urls(db, _visible_exercises)
    exercise_list = [
        {
            **_approved_exercise_extensions(plan, ex, rehab),
            "exercise_id": ex.exercise_id,
            "name": ex.exercise_name,
            "instructions": getattr(ex, "exercise_description", None),
            "sets": ex.sets,
            "reps": ex.reps,
            "hold_seconds": ex.hold_seconds,
            "duration_minutes": getattr(ex, "duration_minutes", None),
            "days_per_week": getattr(ex, "days_per_week", None),
            "frequency": ex.frequency,
            "video_url": media_urls.get(ex.id),
            "video_source": ex.video_source,
            "target_area": ex.target_area,
            "precautions": ex.precautions,
            "contraindications": getattr(ex, "contraindications", None),
            "stop_if_pain_exceeds": ex.stop_if_pain_exceeds,
            "body_system": ex.body_system,
            "evidence_level": ex.evidence_level,
            "evidence_source": getattr(ex, "evidence_source", None),
        }
        for ex in _visible_exercises
    ]

    # Parse goals (stored as JSON string or list)
    import json as _json

    short_goals = []
    long_goals = []
    try:
        short_goals = (
            _json.loads(plan.short_term_goals)
            if isinstance(plan.short_term_goals, str)
            else (plan.short_term_goals or [])
        )
    except Exception:
        short_goals = rehab.get("short_term_goals", [])
    try:
        long_goals = (
            _json.loads(plan.long_term_goals)
            if isinstance(plan.long_term_goals, str)
            else (plan.long_term_goals or [])
        )
    except Exception:
        long_goals = rehab.get("long_term_goals", [])
    if not short_goals and not long_goals:
        # The doctor's goals from the review screen reach the patient too.
        from app.features.plan_generation.domain.plan_goals import projected_goals

        short_goals, long_goals = projected_goals(rehab)

    return {
        "status": plan.status,
        "plan": {
            "plan_id": plan.id,
            # Approval provenance is part of the patient care contract.  The
            # query above already fails closed to active, approved plans; keep
            # the evidence on the wire instead of letting the response model
            # silently erase it.
            "is_approved": bool(plan.is_approved),
            "version_number": plan.version_number,
            # FLOW-012: which version this is, and what replaced it. A client
            # that receives `is_current_version: false` renders history as
            # history and offers none of the acknowledge / start-date actions
            # for it.
            **_version_truth(
                plan, _current_version_plan_id(db, patient_id=patient.id, clinic_id=clinic_id)
            ),
            "approved_at": getattr(plan, "approved_at", None),
            "approved_by_id": getattr(plan, "approved_by_id", None),
            "delivered_at": getattr(plan, "delivered_at", None),
            "planned_start_date": getattr(plan, "planned_start_date", None),
            "earliest_start_days": getattr(plan, "earliest_start_days", 0) or 0,
            "latest_start_days": getattr(plan, "latest_start_days", 14) or 14,
            "diagnosis": plan.diagnosis,
            "condition_name": plan.diagnosis,
            # The language the clinical text below is written in. Defaults to
            # the column default rather than guessing when a legacy row
            # predates the field.
            "output_language": getattr(plan, "output_language", None),
            "status": getattr(plan, "status", "active"),
            "created_at": plan.created_at,
            "start_date": getattr(plan, "actual_start_date", None),
            "expected_end_date": getattr(plan, "expected_end_date", None),
            # The 8 only ever applied when the ATTRIBUTE was missing; a NULL
            # column value passed straight through, so the default never
            # protected anything and invented a length when it did fire.
            "duration_weeks": getattr(plan, "duration_weeks", None),
            "total_phases": getattr(plan, "total_phases", 1),
            "current_phase_number": getattr(plan, "current_phase_number", 1),
            # VENDOR IDENTITY IS NOT PATIENT-FACING.
            #
            # This payload backs `/plans/my/active` and `/plans/my/current` --
            # the PATIENT's own plan. It shipped `engine_version` and
            # `ai_provider` to them, three lines above comments that carefully
            # redact comorbidities, medications and rehab implications from the
            # same view. Which model wrote the plan tells a patient nothing they
            # can act on, and naming a vendor on a clinical document invites a
            # judgement about their care that belongs to their clinician.
            #
            # The web client stopped RENDERING these earlier; that is not the
            # same as not sending them, and frontend hiding is never a control.
            # Provenance is unchanged for operators: `rehab_plans.ai_provider`
            # and `engine_version` are still stored and still exposed on the
            # doctor/audit surfaces.
            "ai_model_version": None,
            "ai_provider": None,
            "patient_summary": rehab.get("patient_summary", ""),
            # These are global statements from the exact approved document,
            # not new patient instructions inferred by the read endpoint.
            # Keep empty current fields authoritative over historical wrappers.
            "reassessment": raw.get("reassessment", rehab.get("reassessment", [])) or [],
            "uncertainty": [],  # doctor-facing caveats; never served to the patient (D7)
            "omitted_sections": raw.get("omitted_sections", rehab.get("omitted_sections", []))
            or [],
            "comorbidities": [],  # REDACTED from patient view,
            "medications": [],  # REDACTED from patient view,
            "rehab_implications": [],  # REDACTED from patient view,
            # GeneratedPlan's governed contract is `diet_plan`.  Keep the
            # patient wire key stable for existing clients, but source it from
            # the current approved plan first.  The legacy
            # `diet_recommendations` fallback is read-only compatibility for
            # historical rows; an absent/empty plan remains empty so the UI
            # never invents universal nutrition or supplement advice.
            "diet_recommendations": (
                raw.get("diet_plan")
                or rehab.get("diet_plan")
                or rehab.get("diet_recommendations")
                or {}
            ),
            "medication_review": {},  # REDACTED from patient view,
            "phases": _patient_visible_phases(rehab, plan.current_phase_number or 1),
            "red_flags": plan.red_flags or rehab.get("red_flags", []),
            "short_term_goals": short_goals,
            "long_term_goals": long_goals,
            "guideline_references": plan.guideline_references
            or rehab.get("guideline_references", []),
            "equipment_needed": rehab.get("equipment_needed", []),
            "caregiver_instructions": "",  # REDACTED from patient view,
            "follow_up_schedule": "",  # REDACTED from patient view,
            "exercises": exercise_list,
            # Advanced clinical features
            "weekly_progression_milestones": [],  # REDACTED from patient view,
            "outcome_measurement_scales": [],  # REDACTED from patient view,
            "daily_schedule": rehab.get("daily_schedule", {}),
            "pain_fatigue_management": rehab.get("pain_fatigue_management", {}),
            "motivational_milestones": rehab.get("motivational_milestones", []),
            "caregiver_daily_checklist": [],  # REDACTED from patient view,
        },
    }


@router.get("/my/active", response_model=ActivePlanResponse)
def get_active_plan(
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Return only the authenticated patient's approved active plan."""
    result = _get_patient_plan_detail(
        token_data=token_data,
        db=db,
        clinic_id=clinic_id,
        visible_statuses=(PlanStatus.ACTIVE.value,),
    )
    if result["plan"] is None:
        result["status"] = "no_active_plan"
    return result


@router.get("/my/current", response_model=ActivePlanResponse)
def get_current_patient_plan(
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    plan_id: Optional[int] = Query(
        None, ge=1, description="Open this plan of mine instead of the latest"
    ),
):
    """Return the latest approved plan the patient may currently act on.

    Delivered plans are visible so the patient can read and acknowledge the
    exact clinician-approved instructions before choosing a start date.
    Approved-but-undelivered drafts remain excluded.
    """
    return _get_patient_plan_detail(
        token_data=token_data,
        db=db,
        clinic_id=clinic_id,
        visible_statuses=(PlanStatus.DELIVERED.value, PlanStatus.ACTIVE.value),
        plan_id=plan_id,
    )


@router.get("/patient/{patient_id}", response_model=List[PatientPlanItem])
def get_patient_plans_for_doctor(
    patient_id: int,
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Get all rehab plans for a specific patient (Doctor view).

    SECURITY:
    - Only verified doctors can access
    - Doctor must be assigned to this patient
    """
    doctor_id = get_user_id_as_int(current_user)

    # Verify doctor is assigned to this patient
    assignment = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(
                doctor_id=doctor_id, patient_id=patient_id, clinic_id=clinic_id
            ),
        )
        .first()
    )

    if not assignment:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=get_message(MessageKey.NOT_ASSIGNED_TO_PATIENT),
        )

    # Get patient's plans
    plans = (
        db.query(RehabPlan)
        .filter(RehabPlan.patient_id == patient_id, RehabPlan.clinic_id == clinic_id)
        .order_by(RehabPlan.created_at.desc())
        .all()
    )

    return [
        {
            "plan_id": p.id,
            "diagnosis": p.diagnosis,
            "plan_text": p.plan_text,
            "status": p.status,
            "is_approved": p.is_approved,
            "version_number": p.version_number,
            "created_at": p.created_at,
            "current_phase_number": p.current_phase_number,
            "total_phases": p.total_phases,
        }
        for p in plans
    ]


# GET /templates is deleted (S9): six hardcoded disease templates (stroke,
# TBI, SCI, TKR, cardiac with fixed durations) - a disease-template engine the
# product principle forbids. No web or mobile caller.


# ============================================================================
# START DATE & SCHEDULING ENDPOINTS
# ============================================================================


class SetStartDateRequest(BaseModel):
    start_date: str  # ISO format date string


class DelayRequest(BaseModel):
    reason: str  # work, travel, pain_flare, fatigue, family, mood, other
    new_start_date: Optional[str] = None
    notes: Optional[str] = None


class PauseRequest(BaseModel):
    reason: str  # pain_flare, work, travel, fatigue, family, mood, other
    notes: Optional[str] = None


class DoctorStartConfigRequest(BaseModel):
    earliest_start_days: Optional[int] = 0
    latest_start_days: Optional[int] = 14
    patient_can_self_delay: Optional[bool] = True
    delay_approval_threshold_days: Optional[int] = 7
    ramp_up_enabled: Optional[bool] = False
    ramp_up_days: Optional[int] = 3
    max_pause_days: Optional[int] = 3


@router.post("/{plan_id}/set-start-date", response_model=PlanActionResponse)
def set_start_date(
    plan_id: int,
    req: SetStartDateRequest,
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Patient selects their start date after receiving the plan.

    The plan becomes active on that date with no further doctor step (owner
    decision, 2026-10-01): at once when the date is today or earlier, otherwise
    through the scheduler's `plan_start_activation` job when the date arrives
    (app/services/plan_activation.py).
    """
    user_id = get_user_id_as_int(token_data)
    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

    # A patient may only act on a plan they may READ, and never on a version
    # their clinician has replaced. 404 for the first (identical to the reads,
    # so nothing about a hidden draft is disclosed), 409 PLAN_SUPERSEDED naming
    # the current plan for the second — see `require_actionable_plan`.
    plan = require_actionable_plan(db, patient_id=patient.id, clinic_id=clinic_id, plan_id=plan_id)

    if plan.status != PlanStatus.DELIVERED.value:
        raise HTTPException(
            status_code=400, detail=f"Cannot set start date in status '{plan.status}'"
        )

    confirmation = (
        db.query(PlanDeliveryConfirmation)
        .filter(
            PlanDeliveryConfirmation.plan_id == plan.id,
            PlanDeliveryConfirmation.patient_id == patient.id,
        )
        .first()
    )
    if not confirmation or not confirmation.acknowledged_at:
        raise HTTPException(
            status_code=409,
            detail="The patient must acknowledge the delivered plan before choosing a start date.",
        )

    try:
        start_date = datetime.fromisoformat(req.start_date.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=400, detail=get_message(MessageKey.INVALID_DATE_FORMAT))

    # Validate against doctor's allowed window
    earliest = (plan.delivered_at or plan.created_at) + timedelta(
        days=plan.earliest_start_days or 0
    )
    latest = (plan.delivered_at or plan.created_at) + timedelta(days=plan.latest_start_days or 14)

    if start_date.date() < earliest.date():
        raise HTTPException(
            status_code=400,
            detail=f"Cannot start before {earliest.date()}. Earliest allowed: {plan.earliest_start_days} days after delivery.",
        )
    if start_date.date() > latest.date():
        raise HTTPException(
            status_code=400,
            detail=f"Cannot start after {latest.date()}. Latest allowed: {plan.latest_start_days} days after delivery.",
        )

    # Store original start if first time
    if not plan.original_start_date:
        plan.original_start_date = start_date

    # The real signed shift against the date the patient had before, in clinic
    # calendar days: the stored date comes back timezone-aware, a chosen one may be naive.
    plan.schedule_shift_days = (clinic_date_of(start_date) - clinic_date_of(plan.planned_start_date or start_date)).days
    plan.planned_start_date = start_date

    # v984: legacy 'awaiting_start' collapsed to 'delivered' — plan stays in
    # delivered state with planned_start_date set until activation.

    # Pending tasks follow the chosen date (none before it, from it onward),
    # committed with the date: a failed reschedule keeps the old date and tasks.
    TaskSchedulerService(db).reschedule_from_start(plan.id)
    db.commit()

    activated = False
    if start_date_reached(plan):
        try:
            activate_delivered_plan(db, plan, actor_user_id=user_id, actor_role="patient")
            activated = True
        except PlanActivationRefused as exc:
            # The chosen date is saved either way; a plan whose schedule could
            # not be built now is activated by the periodic job's next run.
            logger.warning(
                "start-date activation deferred plan_id=%s: %s", plan.id, exc.detail
            )

    return {
        "status": "success",
        "message": "Start date set",
        "planned_start_date": plan.planned_start_date.isoformat(),
        "schedule_shift_days": plan.schedule_shift_days,
        "plan_status": plan.status,
        "activated": activated,
    }


@router.post("/{plan_id}/delay", response_model=PlanActionResponse)
def delay_plan_start(
    plan_id: int,
    req: DelayRequest,
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Patient delays plan start with a reason."""
    user_id = get_user_id_as_int(token_data)
    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

    # A patient may only act on a plan they may READ, and never on a version
    # their clinician has replaced. 404 for the first (identical to the reads,
    # so nothing about a hidden draft is disclosed), 409 PLAN_SUPERSEDED naming
    # the current plan for the second — see `require_actionable_plan`.
    plan = require_actionable_plan(db, patient_id=patient.id, clinic_id=clinic_id, plan_id=plan_id)

    if plan.status != PlanStatus.DELIVERED.value:
        raise HTTPException(status_code=400, detail=f"Cannot delay in status '{plan.status}'")

    valid_reasons = ["work", "travel", "pain_flare", "fatigue", "family", "mood", "other"]
    if req.reason not in valid_reasons:
        raise HTTPException(
            status_code=400, detail=f"Invalid reason. Must be one of: {valid_reasons}"
        )

    # Check if patient can self-delay
    days_since_delivery = 0
    if plan.delivered_at:
        days_since_delivery = (datetime.now(timezone.utc) - _aware_utc(plan.delivered_at)).days

    if not plan.patient_can_self_delay and days_since_delivery > (
        plan.delay_approval_threshold_days or 7
    ):
        raise HTTPException(status_code=403, detail=get_message(MessageKey.DELAY_EXCEEDED))

    plan.delay_reason = req.reason
    plan.delay_notes = req.notes
    # v984: legacy 'delayed' collapsed to 'active' — plan stays in delivered
    # state with delay metadata until the (new) start date activates it.

    # Set new start date if provided
    if req.new_start_date:
        try:
            new_date = datetime.fromisoformat(req.new_start_date.replace("Z", "+00:00"))
            plan.schedule_shift_days = (clinic_date_of(new_date) - clinic_date_of(plan.planned_start_date or new_date)).days
            plan.planned_start_date = new_date
        except ValueError:
            pass

    # Pending tasks follow the new date in the same transaction, as in set_start_date.
    TaskSchedulerService(db).reschedule_from_start(plan.id)
    db.commit()

    # Past the doctor's own threshold the care team is told -- through the
    # router, once. This path used to set auto_alert_sent and answer
    # "doctor_alerted": true while sending nothing. The flag is now set only
    # when the notice reached the care team (inbox or delivered), so a notice
    # that failed is tried again at the next delay, and the answer states the
    # router's outcome (care_team_notice), never an assumed alert.
    care_team_notice = None
    if (
        days_since_delivery >= (plan.delay_approval_threshold_days or 7)
        and not plan.auto_alert_sent
    ):
        from app.models.user import User as _User
        from app.services.care_team_notice import notify_care_team

        _u = db.query(_User).filter(_User.id == patient.user_id).first()
        _pname = (getattr(_u, "full_name", None) or f"#{patient.id}") if _u else f"#{patient.id}"
        notice = notify_care_team(
            db,
            "patient_plan_start_delayed",
            patient_id=patient.id,
            template_key="patient_plan_start_delayed",
            template_params={
                "patient_id": patient.id,
                "patient_name": _pname,
                "reason": (req.reason or "").replace("_", " "),
                "days": days_since_delivery,
            },
            severity="normal",
            reference_type="rehab_plan",
            reference_id=plan.id,
        )
        if notice.reached_care_team:
            plan.auto_alert_sent = True
            db.commit()
        care_team_notice = notice.state

    return {
        "status": "success",
        "message": "Plan start delayed",
        "delay_reason": plan.delay_reason,
        "delay_count": plan.delay_count,
        "care_team_notice": care_team_notice,
        "can_still_self_delay": plan.patient_can_self_delay
        or days_since_delivery < (plan.delay_approval_threshold_days or 7),
    }


def _patient_and_own_plan(
    db: Session, user_id: int, plan_id: int, clinic_id: int
) -> tuple[Patient, RehabPlan]:
    """The calling patient and one plan of theirs they may ACT on.

    Ownership was the only gate here, so pause and resume both accepted a
    plan the reads refuse to serve and a version the clinician had
    already replaced — a patient could pause a plan that was no longer theirs
    to pause. The projection is now the one every patient read uses.
    """
    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

    plan = require_actionable_plan(db, patient_id=patient.id, clinic_id=clinic_id, plan_id=plan_id)
    return patient, plan


@router.post("/{plan_id}/pause", response_model=PlanActionResponse)
async def pause_plan(
    plan_id: int,
    req: PauseRequest,
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Patient pauses active plan due to flare-up or other reason."""
    user_id = get_user_id_as_int(token_data)
    patient, plan = await db_in_thread(
        lambda: _patient_and_own_plan(db, user_id, plan_id, clinic_id)
    )

    if plan.status != PlanStatus.ACTIVE.value:
        raise HTTPException(status_code=400, detail=get_message(MessageKey.CAN_ONLY_PAUSE_ACTIVE))

    valid_reasons = list(PATIENT_PAUSE_REASONS)
    if req.reason not in valid_reasons:
        raise HTTPException(
            status_code=400, detail=f"Invalid reason. Must be one of: {valid_reasons}"
        )

    plan.pause_reason = req.reason
    plan.pause_notes = req.notes
    plan.transition_to(PlanStatus.PAUSED.value)

    # Check if reason is concerning → trigger safety
    concerning_reasons = ["pain_flare", "medical"]
    safety_check_needed = req.reason in concerning_reasons

    await db_in_thread(db.commit)

    # Tell the doctor the patient self-paused. Tier-2 (coalesced) so a
    # pain-flare pause surfaces promptly rather than waiting for a digest.
    try:
        from app.services.notification_router import notify_async
        from app.models.user import User as _User

        _u = await db_in_thread(lambda: db.query(_User).filter(_User.id == patient.user_id).first())
        _pname = (getattr(_u, "full_name", None) or f"#{patient.id}") if _u else f"#{patient.id}"
        await notify_async(
            db,
            "patient_self_paused",
            patient_id=patient.id,
            template_key="patient_self_paused",
            template_params={
                "patient_name": _pname,
                "reason": (req.reason or "").replace("_", " "),
            },
            severity="high",
            reference_type="rehab_plan",
            reference_id=plan.id,
        )
    except Exception:
        # A dropped clinician notification must leave a trace. The request still succeeds -- failing the user's action because a notification could not be sent would be worse -- but the failure is no longer invisible.
        logger.exception("notification dispatch failed")

    return {
        "status": "success",
        "message": "Plan paused",
        "pause_reason": plan.pause_reason,
        "pause_count": plan.pause_count,
        "max_pause_days": plan.max_pause_days,
        "safety_check_on_resume": safety_check_needed,
        "gentle_reminders": True,
    }


@router.post("/{plan_id}/resume", response_model=PlanActionResponse)
async def resume_plan(
    plan_id: int,
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Patient resumes a paused plan. Schedule auto-shifts."""
    user_id = get_user_id_as_int(token_data)
    patient, plan = await db_in_thread(
        lambda: _patient_and_own_plan(db, user_id, plan_id, clinic_id)
    )

    if plan.status != PlanStatus.PAUSED.value:
        raise HTTPException(status_code=400, detail=get_message(MessageKey.PLAN_NOT_PAUSED))

    # Calculate pause duration and shift schedule
    pause_days = 0
    if plan.paused_at:
        pause_days = (datetime.now(timezone.utc) - _aware_utc(plan.paused_at)).days

    plan.total_pause_days = (plan.total_pause_days or 0) + pause_days
    plan.schedule_shift_days = (plan.schedule_shift_days or 0) + pause_days
    plan.transition_to(PlanStatus.ACTIVE.value)

    await db_in_thread(db.commit)

    # Tell the doctor the patient self-resumed. Tier-3 digest — lower urgency
    # than a pause.
    try:
        from app.services.notification_router import notify_async
        from app.models.user import User as _User

        _u = await db_in_thread(lambda: db.query(_User).filter(_User.id == patient.user_id).first())
        _pname = (getattr(_u, "full_name", None) or f"#{patient.id}") if _u else f"#{patient.id}"
        await notify_async(
            db,
            "patient_self_resumed",
            patient_id=patient.id,
            template_key="patient_self_resumed",
            template_params={"patient_name": _pname, "pause_days": pause_days},
            reference_type="rehab_plan",
            reference_id=plan.id,
        )
    except Exception:
        # A dropped clinician notification must leave a trace. The request still succeeds -- failing the user's action because a notification could not be sent would be worse -- but the failure is no longer invisible.
        logger.exception("notification dispatch failed")

    return {
        "status": "success",
        "message": "Plan resumed",
        "pause_duration_days": pause_days,
        "total_pause_days": plan.total_pause_days,
        "schedule_shifted_by": plan.schedule_shift_days,
    }


@router.get("/{plan_id}/schedule-status", response_model=ScheduleStatusResponse)
def get_schedule_status(
    plan_id: int,
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get current scheduling status for a plan."""
    user_id = get_user_id_as_int(token_data)
    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

    # Ownership was the ONLY gate here: this read served the delivery, delay and
    # pause metadata of any plan row the patient owned, including an
    # approved-but-undelivered draft that every other patient read refuses to
    # show them. A patient read authorizes on visibility, not just ownership.
    plan = (
        _patient_readable_plans(db, patient_id=patient.id, clinic_id=clinic_id)
        .filter(RehabPlan.id == plan_id)
        .first()
    )
    if not plan:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PLAN_NOT_FOUND))

    now = datetime.now(timezone.utc)
    days_since_delivery = (now - _aware_utc(plan.delivered_at)).days if plan.delivered_at else 0

    # FLOW-012. This read backs the start-date / delay actions, and
    # it accepts any plan id the patient owns. A replaced version kept
    # `status="delivered"`, so `can_start_now` could come back true for a plan
    # the clinician had already superseded — the client would then offer to
    # start yesterday's instructions.
    version = _version_truth(
        plan, _current_version_plan_id(db, patient_id=patient.id, clinic_id=clinic_id)
    )

    return {
        "status": "success",
        "plan_status": plan.status,
        **version,
        "planned_start_date": plan.planned_start_date.isoformat()
        if plan.planned_start_date
        else None,
        "actual_start_date": plan.actual_start_date.isoformat() if plan.actual_start_date else None,
        "original_start_date": plan.original_start_date.isoformat()
        if plan.original_start_date
        else None,
        "schedule_shift_days": plan.schedule_shift_days or 0,
        "earliest_start_days": plan.earliest_start_days or 0,
        "latest_start_days": plan.latest_start_days or 14,
        "days_since_delivery": days_since_delivery,
        "delay_reason": plan.delay_reason,
        "delay_count": plan.delay_count or 0,
        "is_paused": plan.is_paused,
        "pause_reason": plan.pause_reason,
        "pause_count": plan.pause_count or 0,
        "total_pause_days": plan.total_pause_days or 0,
        # Every one of these columns is nullable, and all five reached no client
        # until this branch declared them — a NULL would have arrived as JSON
        # `null` on a flag the client reads as a yes/no, and an enabled ramp-up
        # with NULL days failed response validation outright (500). Normalizing
        # at the boundary costs nothing while no client has seen the old shape.
        "ramp_up_enabled": bool(plan.ramp_up_enabled),
        "ramp_up_days": (plan.ramp_up_days or 0) if plan.ramp_up_enabled else 0,
        "patient_can_self_delay": bool(plan.patient_can_self_delay),
        # Startability turns on whether a replacement the patient CAN OPEN
        # exists, not on the raw version flag: a draft they cannot see must
        # never block them from starting the plan they were actually given.
        # No readiness review stands in the way any more (2026-10-01): a
        # delivered plan the patient still holds can start once they choose.
        "can_start_now": bool(
            plan.status == PlanStatus.DELIVERED.value
            and version["superseded_by_plan_id"] is None
        ),
    }


@router.put("/{plan_id}/doctor-config", response_model=DoctorConfigResponse)
def update_doctor_start_config(
    plan_id: int,
    req: DoctorStartConfigRequest,
    token_data=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Doctor configures start window, delay rules, ramp-up, and pause limits."""
    user_id = get_user_id_as_int(token_data)

    plan = assigned_doctor_plan(db, user_id, plan_id, clinic_id)

    if req.earliest_start_days is not None:
        plan.earliest_start_days = req.earliest_start_days
    if req.latest_start_days is not None:
        plan.latest_start_days = req.latest_start_days
    if req.patient_can_self_delay is not None:
        plan.patient_can_self_delay = req.patient_can_self_delay
    if req.delay_approval_threshold_days is not None:
        plan.delay_approval_threshold_days = req.delay_approval_threshold_days
    if req.ramp_up_enabled is not None:
        plan.ramp_up_enabled = req.ramp_up_enabled
    if req.ramp_up_days is not None:
        plan.ramp_up_days = req.ramp_up_days
    if req.max_pause_days is not None:
        plan.max_pause_days = req.max_pause_days

    db.commit()

    return {
        "status": "success",
        "message": "Start configuration updated",
        "config": {
            "earliest_start_days": plan.earliest_start_days,
            "latest_start_days": plan.latest_start_days,
            "patient_can_self_delay": plan.patient_can_self_delay,
            "delay_approval_threshold_days": plan.delay_approval_threshold_days,
            "ramp_up_enabled": plan.ramp_up_enabled,
            "ramp_up_days": plan.ramp_up_days,
            "max_pause_days": plan.max_pause_days,
        },
    }


# -- Nudge Engine Endpoint ----------------------------------
from app.services.nudge_engine import NudgeEngine
# SHADOW FIX: from app.schemas.responses import ActivePlanResponse, DoctorConfigResponse, NudgesResponse, PlanActionResponse, ScheduleStatusResponse, TemplatesResponse


@router.get("/nudges", response_model=NudgesResponse)
def get_patient_nudges(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get personalized nudges for the current patient."""
    patient = (
        db.query(Patient)
        .filter(Patient.user_id == current_user.id, Patient.clinic_id == clinic_id)
        .first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    # Base UI locale, not the raw stored code: a patient may now be recorded as
    # "uz-cyrl" (a plan-content script), and the nudge templates are keyed by
    # base locale only.
    language = normalize_language(getattr(patient, "primary_language", None))
    nudges = NudgeEngine.generate_nudges(
        patient_id=patient.id,
        db=db,
        language=language,
        max_nudges=3,
    )
    return {"nudges": nudges, "count": len(nudges)}
