"""
Gamification API Endpoints
==========================
Points, streaks, badges, and levels for patient engagement.
"""

import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.api.deps import get_current_user, get_current_clinic_id
from app.services.gamification_service import GamificationService
from app.models.patient import Patient
from app.core.messages import get_message, MessageKey

from app.schemas.responses import (
    AwardPointsResponse,
    BadgeListResponse,
    GamificationStatsResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/stats", response_model=GamificationStatsResponse)
def get_gamification_stats(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Get patient's gamification stats.
    Returns: total_points, level, level_name, current_streak, longest_streak, badges_earned
    """
    user_id = current_user.id
    role = current_user.role

    if role != "patient":
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.ONLY_PATIENTS_CAN_ACCESS_GAMIFICATION)
        )

    patient = (
        db.query(Patient)
        .filter(Patient.user_id == int(user_id), Patient.clinic_id == clinic_id)
        .first()
    )

    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PROFILE_NOT_FOUND))

    service = GamificationService(db)
    stats = service.get_patient_stats(patient.id)

    return stats


@router.post("/award", response_model=AwardPointsResponse)
def award_points(
    reason: str,
    description: str = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Award points to current patient for completing an action.
    Valid reasons: exercise_completed, all_daily_exercises, video_watched, checkin_submitted, etc.
    """
    user_id = current_user.id
    role = current_user.role

    if role != "patient":
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.ONLY_PATIENTS_CAN_EARN_POINTS)
        )

    patient = (
        db.query(Patient)
        .filter(Patient.user_id == int(user_id), Patient.clinic_id == clinic_id)
        .first()
    )

    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PROFILE_NOT_FOUND))

    service = GamificationService(db)
    result = service.award_points(patient.id, reason, description)
    # AUDIT-FIX-V4: Notify on point award
    try:
        _notify_achievement(
            db, patient.id, "Points Earned!", f"You earned points for: {description or reason}"
        )
    except Exception:
        logger.exception("[Gamification] achievement notice failed")

    return result


@router.get("/badges", response_model=BadgeListResponse)
def get_badges(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get all badges earned by current patient."""
    from app.models.gamification import Badge, PatientBadge

    user_id = current_user.id
    role = current_user.role

    if role != "patient":
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.ONLY_PATIENTS_CAN_VIEW_BADGES)
        )

    patient = (
        db.query(Patient)
        .filter(Patient.user_id == int(user_id), Patient.clinic_id == clinic_id)
        .first()
    )

    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PROFILE_NOT_FOUND))

    # Get earned badges
    earned = (
        db.query(PatientBadge, Badge)
        .join(Badge, PatientBadge.badge_id == Badge.id)
        .filter(PatientBadge.patient_id == patient.id)
        .all()
    )

    # Get all available badges
    all_badges = db.query(Badge).filter(Badge.is_active == True).all()

    earned_ids = {pb.badge_id for pb, _ in earned}

    return {
        "earned": [
            {
                "id": b.id,
                "code": b.code,
                "name": b.name,
                "description": b.description,
                "icon": b.icon,
                "earned_at": pb.earned_at.isoformat() if pb.earned_at else None,
            }
            for pb, b in earned
        ],
        "available": [
            {
                "id": b.id,
                "code": b.code,
                "name": b.name,
                "description": b.description,
                "icon": b.icon,
                "requirement_type": b.requirement_type,
                "requirement_value": b.requirement_value,
                "locked": b.id not in earned_ids,
            }
            for b in all_badges
        ],
    }


@router.get("/leaderboard", response_model=list[dict])  # FM-03 FIX
def get_leaderboard(
    limit: int = 10, db: Session = Depends(get_db), current_user=Depends(get_current_user)
):
    """Get top patients by points (anonymized for privacy)."""
    from app.models.gamification import PatientPoints

    top_patients = (
        db.query(PatientPoints).order_by(PatientPoints.total_points.desc()).limit(limit).all()
    )

    return [
        {
            "rank": i + 1,
            "level": p.level,
            "level_name": p.level_name,
            "total_points": p.total_points,
            "current_streak": p.current_streak,
        }
        for i, p in enumerate(top_patients)
    ]


# NOTIF-SYSTEM-v1


# ─── NOTIF-SYSTEM: Achievement notification helper ───
def _notify_achievement(db, patient_id: int, title: str, body: str):
    """Non-blocking achievement notification."""
    try:
        from app.services.notification_router import notify

        notify(db, "progress_achievement", patient_id=patient_id, title=title, body=body)
    except Exception:
        # Never block gamification for a notification failure, never hide one.
        logger.exception("[Gamification] achievement notice dispatch failed")
