"""
Patient Dashboard API — Safe, Sliced View
==========================================
CORE POLICY: Patient NEVER sees full plan.
These endpoints return computed slices only.

Endpoints:
  GET /api/dashboard/today          — Today's tasks only
  GET /api/dashboard/preview        — Next 7 days (configurable)
  GET /api/dashboard/progress       — Simple adherence + pain trend
  GET /api/dashboard/phases         — Locked future placeholders
  GET /api/dashboard/unlock-check   — Am I eligible for phase unlock?

Doctor endpoints:
  PUT /api/dashboard/visibility     — Configure visibility rules
  POST /api/dashboard/unlock-phase  — Doctor unlocks next phase
  POST /api/dashboard/lock          — Doctor locks progression
  POST /api/dashboard/unlock        — Doctor resumes a locked progression
"""

from app.api.deps import get_current_user
from sqlalchemy.orm import Session
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from app.schemas.dashboard import (
    DashboardTodayResponse,
    DashboardPreviewResponse,
    DashboardWindowResponse,
    DashboardProgressResponse,
    DashboardPhasesResponse,
    UnlockCheckResponse,
    VisibilityResponse,
    PhaseActionResponse,
    StreakResponse,
    AdaptiveStatusResponse,
)
from typing import Optional

from app.db.database import get_db
from app.api.deps import (
    require_patient,
    require_verified_doctor,
    get_user_id_as_int,
    get_current_clinic_id,
)
from app.models.patient import Patient
from app.api.deps.plan_access import assigned_doctor_plan
from app.models.plan_visibility import PlanVisibilityRule
from app.core.clinic_time import clinic_today
from app.services.adherence import current_streak, day_records
from app.services.task_scheduler import TaskSchedulerService
from app.services.notification_templates import resolve_user_lang
from app.services.plan_slicer import PATIENT_MAX_VISIBLE_DAYS, PlanSlicer
from app.core.messages import get_message, MessageKey
# SHADOW FIX: from app.schemas.responses import AdaptiveStatusResponse, DashboardPhasesResponse, DashboardPreviewResponse, DashboardProgressResponse, DashboardTodayResponse, PhaseActionResponse, StreakResponse, UnlockCheckResponse, VisibilityResponse

router = APIRouter()


# ============================================================================
# PATIENT ENDPOINTS (safe, sliced)
# ============================================================================


@router.get("/today", response_model=DashboardTodayResponse)
def get_today(
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Patient's today view. Only current day tasks."""
    user_id = get_user_id_as_int(token_data)
    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

    slicer = PlanSlicer(db)
    today = slicer.get_patient_today(patient.id)
    # Full exercise days in a row -- the same figure as the progress page's streak card.
    day = clinic_today()
    today["streak"] = current_streak(day_records(db, patient.id, clinic_id, until=day), today=day)
    return today


@router.get("/preview", response_model=DashboardPreviewResponse)
def get_preview(
    days: int = 7,
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Next N days preview. Respects doctor-configured window."""
    user_id = get_user_id_as_int(token_data)
    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

    slicer = PlanSlicer(db)
    # The slicer enforces the hard patient horizon; this mirrors it at the edge.
    return slicer.get_patient_preview(patient.id, min(days, PATIENT_MAX_VISIBLE_DAYS))


@router.get("/window", response_model=DashboardWindowResponse)
def get_window(
    days: int = 3,
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Full-detail rolling window: today + the next (days-1) days, every day with
    full task detail (sets/reps/video). Respects the doctor-configured preview
    window and is hard-capped at 14 days. This is the patient dashboard's primary
    plan view — the patient sees a complete short horizon, not the whole plan."""
    user_id = get_user_id_as_int(token_data)
    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

    slicer = PlanSlicer(db)
    # The slicer enforces the hard patient horizon; this mirrors it at the edge.
    return slicer.get_patient_window(patient.id, min(days, PATIENT_MAX_VISIBLE_DAYS))


@router.get("/progress", response_model=DashboardProgressResponse)
def get_progress(
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Simple progress summary. No clinical detail exposure."""
    user_id = get_user_id_as_int(token_data)
    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

    slicer = PlanSlicer(db)
    return slicer.get_patient_progress_summary(patient.id)


@router.get("/phases", response_model=DashboardPhasesResponse)
def get_phases(
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Locked future phases. Shows milestones, NOT content."""
    user_id = get_user_id_as_int(token_data)
    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

    slicer = PlanSlicer(db)
    return slicer.get_locked_future(patient.id, resolve_user_lang(db, user_id))


@router.get("/unlock-check", response_model=UnlockCheckResponse)
def check_unlock_eligibility(
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Check if patient qualifies for next phase unlock."""
    user_id = get_user_id_as_int(token_data)
    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

    slicer = PlanSlicer(db)
    return slicer.check_phase_unlock(patient.id)


# ============================================================================
# DOCTOR ENDPOINTS (full control)
# ============================================================================


class VisibilityConfigRequest(BaseModel):
    preview_days: Optional[int] = None
    show_rest_days: Optional[bool] = None
    phase_unlock_mode: Optional[str] = None
    min_adherence_to_unlock: Optional[int] = None
    min_days_in_phase: Optional[int] = None
    require_doctor_approval: Optional[bool] = None
    auto_lock_on_red_flag: Optional[bool] = None
    locked_phase_message: Optional[str] = None
    future_content_message: Optional[str] = None
    rest_day_message: Optional[str] = None


@router.put("/visibility/{plan_id}", response_model=VisibilityResponse)
def update_visibility_config(
    plan_id: int,
    req: VisibilityConfigRequest,
    token_data=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Doctor configures what patient can see."""
    user_id = get_user_id_as_int(token_data)

    plan = assigned_doctor_plan(db, user_id, plan_id, clinic_id)

    visibility = db.query(PlanVisibilityRule).filter(PlanVisibilityRule.plan_id == plan_id).first()

    if not visibility:
        visibility = PlanVisibilityRule(plan_id=plan_id, patient_id=plan.patient_id)
        db.add(visibility)

    for field, value in req.dict(exclude_none=True).items():
        setattr(visibility, field, value)

    db.commit()
    return {
        "status": "success",
        "message": "Visibility rules updated",
        "config": {
            "preview_days": visibility.preview_days,
            "phase_unlock_mode": visibility.phase_unlock_mode,
            "min_adherence_to_unlock": visibility.min_adherence_to_unlock,
            "require_doctor_approval": visibility.require_doctor_approval,
            "auto_lock_on_red_flag": visibility.auto_lock_on_red_flag,
            "current_unlocked_phase": visibility.current_unlocked_phase,
        },
    }


@router.post("/unlock-phase/{plan_id}", deprecated=True, status_code=307)
def doctor_unlock_phase(
    plan_id: int,
    _token_data=Depends(require_verified_doctor()),
):
    """Compatibility alias for the single atomic phase-progression workflow."""
    return RedirectResponse(
        url=f"/api/progression/plans/{plan_id}/advance-phase",
        status_code=307,
    )


@router.post("/lock/{plan_id}", response_model=PhaseActionResponse)
def doctor_lock_progression(
    plan_id: int,
    reason: str = "Doctor paused progression for safety review",
    token_data=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Doctor locks patient progression (safety concern)."""
    from datetime import datetime, timezone

    user_id = get_user_id_as_int(token_data)

    assigned_doctor_plan(db, user_id, plan_id, clinic_id)

    visibility = db.query(PlanVisibilityRule).filter(PlanVisibilityRule.plan_id == plan_id).first()

    if not visibility:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.VISIBILITY_NOT_FOUND))

    visibility.is_locked = True
    visibility.lock_reason = reason
    visibility.locked_at = datetime.now(timezone.utc)
    visibility.locked_by = user_id

    db.commit()

    return {
        "status": "success",
        "message": "Progression locked",
        "reason": reason,
    }


@router.post("/unlock/{plan_id}", response_model=PhaseActionResponse)
def doctor_unlock_progression(
    plan_id: int,
    reason: str = "Doctor resumed progression after safety review",
    token_data=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Doctor resumes a progression they locked.

    The mirror of `doctor_lock_progression`, and the reason it exists: `/lock`
    shipped without one. `/unlock-phase` is NOT it — that is a 307 to
    `advance-phase`, which moves the patient FORWARD a phase. A doctor who
    paused a plan for a safety review and then cleared it had no way to put
    the plan back where it was; the only endpoint named "unlock" would have
    advanced the patient instead.

    Clears the whole lock tuple rather than just the flag, so a later read of
    `lock_reason` cannot describe a lock that is no longer in force.
    """
    user_id = get_user_id_as_int(token_data)

    assigned_doctor_plan(db, user_id, plan_id, clinic_id)

    visibility = db.query(PlanVisibilityRule).filter(PlanVisibilityRule.plan_id == plan_id).first()
    if not visibility:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.VISIBILITY_NOT_FOUND))

    was_locked = bool(visibility.is_locked)
    visibility.is_locked = False
    visibility.lock_reason = None
    visibility.locked_at = None
    visibility.locked_by = None

    db.commit()

    return {
        "status": "success",
        "message": "Progression resumed" if was_locked else "Progression was not locked",
        "reason": reason,
    }


@router.get("/streak", response_model=StreakResponse)
def get_patient_streak(
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Get patient's exercise streak and adherence stats.
    Returns: current_streak, adherence_7d, adherence_30d
    """
    user_id = int(current_user.id if not isinstance(current_user, dict) else current_user["id"])
    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PROFILE_NOT_FOUND))

    scheduler = TaskSchedulerService(db)
    stats = scheduler.get_patient_streak(patient.id, clinic_id)

    return {"success": True, "patient_id": patient.id, **stats}


@router.get("/adaptive-status", response_model=AdaptiveStatusResponse)
def get_adaptive_status(
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Check if today's tasks were adaptively adjusted.
    Shows patient why their workout changed.
    """
    from datetime import date as date_type

    user_id = int(current_user.id if not isinstance(current_user, dict) else current_user["id"])
    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PROFILE_NOT_FOUND))

    from app.models.daily_task import DailyTask as DT

    today = date_type.today()
    tasks = (
        db.query(DT)
        .filter(DT.patient_id == patient.id, DT.scheduled_date == today, DT.ai_adjusted == True)
        .all()
    )

    if not tasks:
        return {"adjusted": False, "message": "Standard workout today"}

    reason = tasks[0].adjustment_reason or "adaptive"
    reason_messages = {
        "red_flag_or_severe_pain": "Workout reduced — your body needs extra recovery today",
        "consecutive_high_pain": "Lighter session today — pain levels were high recently",
        "low_completion_rate": "Adjusted workout — we've made it more manageable",
        "progression_earned": "Great work! Workout intensity increased — you've earned it!",
    }

    return {
        "adjusted": True,
        "task_count": len(tasks),
        "reason": reason,
        "message": reason_messages.get(reason, "Workout adjusted based on your recent feedback"),
        "sample_change": {
            "exercise": tasks[0].exercise_name,
            "original_sets": tasks[0].original_sets,
            "adjusted_sets": tasks[0].prescribed_sets,
            "original_reps": tasks[0].original_reps,
            "adjusted_reps": tasks[0].prescribed_reps,
        }
        if tasks[0].original_sets
        else None,
    }
