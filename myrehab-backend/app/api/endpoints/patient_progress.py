"""
Patient Progress API Endpoints
==============================
Manage patient's dynamic progress state (RehabProgress).
- GET  /api/patient/progress              - Get current progress
- POST /api/patient/progress/complete-day - Mark day complete
- POST /api/patient/progress/miss-day     - Record a missed day
- GET  /api/patient/progress/stats        - Get adherence stats

Tenancy: every query is filtered by `clinic_id` resolved from the JWT
claim + `X-Clinic-Slug` header. A patient enrolled in multiple clinics
returns the row for the active clinic only.
"""

from app.core.clinic_time import clinic_today
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.api.deps import require_role, get_current_clinic_id
from app.models.user import User
from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan
from app.models.rehab_progress import RehabProgress
from app.core.messages import get_message, MessageKey

from app.schemas.responses import (
    ProgressStatsResponse,
    DayCompleteResponse,
    PatientProgressSummaryResponse,
)


router = APIRouter()


def _get_patient(db: Session, user: User, clinic_id: int) -> Patient:
    patient = (
        db.query(Patient)
        .filter(
            Patient.user_id == user.id,
            Patient.clinic_id == clinic_id,
        )
        .first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PROFILE_NOT_FOUND))
    return patient


@router.get("", response_model=PatientProgressSummaryResponse)
def get_my_progress(
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get current patient's progress state."""
    patient = _get_patient(db, current_user, clinic_id)

    progress = (
        db.query(RehabProgress)
        .filter(
            RehabProgress.patient_id == patient.id,
        )
        .first()
    )

    if not progress:
        active_plan = (
            db.query(RehabPlan)
            .filter(
                RehabPlan.patient_id == patient.id,
                RehabPlan.clinic_id == clinic_id,
                RehabPlan.status == "active",
                RehabPlan.is_approved == True,
            )
            .first()
        )

        if not active_plan:
            return {
                "status": "no_active_plan",
                "progress": None,
                "message": "No active rehabilitation plan found",
            }

        progress = RehabProgress(
            patient_id=patient.id,
            plan_id=active_plan.id,
            current_day=1,
            current_phase=1,
            plan_start_date=clinic_today(),
        )
        db.add(progress)
        db.commit()
        db.refresh(progress)

    return {
        "status": "active" if not progress.is_paused else "paused",
        "progress": {
            "current_day": progress.current_day,
            "current_phase": progress.current_phase,
            "plan_id": progress.plan_id,
            "plan_start_date": progress.plan_start_date,
            "last_completed_date": progress.last_completed_date,
            "is_paused": progress.is_paused,
            "pause_reason": progress.pause_reason,
            "regression_level": progress.regression_level,
            "dose_modifier": progress.dose_modifier,
            "current_streak": progress.current_streak,
            "longest_streak": progress.longest_streak,
            "total_days_completed": progress.total_days_completed,
            "total_days_missed": progress.total_days_missed,
            "overall_adherence_percent": progress.overall_adherence_percent,
            "next_review_date": progress.next_review_date,
        },
    }


@router.post("/complete-day", response_model=DayCompleteResponse)
def complete_today(
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Mark today as completed and advance to next day."""
    patient = _get_patient(db, current_user, clinic_id)

    progress = (
        db.query(RehabProgress)
        .filter(
            RehabProgress.patient_id == patient.id,
        )
        .first()
    )

    if not progress:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PROGRESS_NOT_FOUND))

    if progress.is_paused:
        raise HTTPException(
            status_code=400, detail=get_message(MessageKey.PLAN_PAUSED_CONTACT_DOCTOR)
        )

    if progress.last_completed_date == clinic_today():
        return {
            "status": "already_completed",
            "message": "Today's exercises already marked complete",
            "current_day": progress.current_day,
        }

    progress.advance_day()

    total_days = progress.total_days_completed + progress.total_days_missed
    if total_days > 0:
        progress.overall_adherence_percent = (progress.total_days_completed / total_days) * 100

    db.commit()

    return {
        "status": "success",
        "message": f"Day {progress.current_day - 1} completed! Moving to Day {progress.current_day}",
        "current_day": progress.current_day,
        "current_streak": progress.current_streak,
        "total_days_completed": progress.total_days_completed,
    }


@router.post("/miss-day", response_model=DayCompleteResponse)
def miss_day(
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Record a missed day (called by system or patient)."""
    patient = _get_patient(db, current_user, clinic_id)

    progress = (
        db.query(RehabProgress)
        .filter(
            RehabProgress.patient_id == patient.id,
        )
        .first()
    )

    if not progress:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PROGRESS_NOT_FOUND))

    progress.miss_day()

    total_days = progress.total_days_completed + progress.total_days_missed
    if total_days > 0:
        progress.overall_adherence_percent = (progress.total_days_completed / total_days) * 100

    db.commit()

    return {
        "status": "recorded",
        "message": "Missed day recorded",
        "current_streak": progress.current_streak,
        "total_days_missed": progress.total_days_missed,
    }


@router.get("/stats", response_model=ProgressStatsResponse)
def get_progress_stats(
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get detailed adherence statistics."""
    patient = _get_patient(db, current_user, clinic_id)

    progress = (
        db.query(RehabProgress)
        .filter(
            RehabProgress.patient_id == patient.id,
        )
        .first()
    )

    if not progress:
        return {"status": "no_data", "stats": None}

    plan = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.id == progress.plan_id,
            RehabPlan.clinic_id == clinic_id,
        )
        .first()
    )
    total_plan_days = plan.duration_days if plan and plan.duration_days else 90

    days_remaining = max(0, total_plan_days - progress.current_day + 1)
    percent_complete = (
        min(100, (progress.current_day - 1) / total_plan_days * 100) if total_plan_days > 0 else 0
    )

    return {
        "status": "active",
        "stats": {
            "current_day": progress.current_day,
            "total_plan_days": total_plan_days,
            "days_remaining": days_remaining,
            "percent_complete": round(percent_complete, 1),
            "current_streak": progress.current_streak,
            "longest_streak": progress.longest_streak,
            "total_completed": progress.total_days_completed,
            "total_missed": progress.total_days_missed,
            "adherence_rate": round(progress.overall_adherence_percent or 0, 1),
            "dose_modifier": progress.dose_modifier,
            "regression_level": progress.regression_level,
            "warning_flares": progress.warning_flares_count,
            "adverse_flares": progress.adverse_flares_count,
        },
    }
