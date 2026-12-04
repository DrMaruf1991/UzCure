# AUDIT-FIX-V4
"""Daily Check-In API Endpoints with Flare Classification v3.0"""

# NOTIF-SYSTEM-v1
import logging
from app.core.clinic_time import clinic_today
from app.core.db_thread import db_in_thread
from datetime import datetime, timedelta, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.api.deps import (
    require_role,
    require_verified_doctor,
    get_current_user,
    get_current_clinic_id,
)
from app.models.user import User
from app.models.patient import Patient
from app.models.doctor_patient import (
    DoctorPatient,
    active_assignment_filter,
)
from app.models.daily_log import DailyLog
from app.models.rehab_plan import RehabPlan
from app.models.message import Message, MessageType
from app.schemas.checkin import (
    DailyCheckIn,
    SomethingWrong,
    CheckInResponse,
    SomethingWrongResponse,
    TodayCheckinResponse,
    PendingCheckinItem,
)
from app.core.messages import get_message, MessageKey
from app.domain.plan.lifecycle import PlanStatus
# SHADOW FIX: from app.schemas.responses import CheckInResponse, SomethingWrongResponse, TodayCheckinResponse

router = APIRouter()
logger = logging.getLogger(__name__)


def get_patient_baseline_pain(db: Session, patient_id: int, clinic_id: int) -> Optional[int]:
    """Return only a clinician-approved baseline from the active plan."""
    plan = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.patient_id == patient_id,
            RehabPlan.clinic_id == clinic_id,
            RehabPlan.status == PlanStatus.ACTIVE.value,
        )
        .first()
    )
    return plan.baseline_pain_score if plan else None


def notify_clinician(
    db: Session,
    patient_id: int,
    reason: str,
    clinic_id: int,
    sender_user_id: int,
    daily_log_id: int | None = None,
) -> bool:
    """Route one explicit patient-reported concern to the assigned clinician."""
    from app.services.checkin_review import stage_clinician_alert_message

    return stage_clinician_alert_message(
        db,
        patient_id=patient_id,
        clinic_id=clinic_id,
        sender_user_id=sender_user_id,
        content=f"Patient-reported concern requires review: {reason}",
        trigger_type="patient_reported_concern",
        trigger_id=daily_log_id,
    )


@router.post("/daily", response_model=CheckInResponse)
def submit_checkin(
    checkin: DailyCheckIn,
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Submit daily check-in with automatic flare classification."""
    patient = (
        db.query(Patient)
        .filter(Patient.user_id == current_user.id, Patient.clinic_id == clinic_id)
        .first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

    today = clinic_today()

    # Get baseline pain
    baseline_pain = get_patient_baseline_pain(db, patient.id, clinic_id)

    # Get-or-create the day's log atomically (race-safe: concurrent check-ins
    # converge on one row per patient+day instead of duplicating).
    from app.services.daily_log_repo import get_or_create_daily_log

    log = get_or_create_daily_log(db, patient.id, today)
    for field, value in checkin.model_dump(exclude_unset=True).items():
        setattr(log, field, value)
    log.updated_at = datetime.now(timezone.utc)
    log.pain_baseline = baseline_pain

    # Classify flare (v3.0)
    flare_type, flare_reason = log.classify_flare(baseline_pain)
    log.flare_type = flare_type.value if flare_type else None
    log.flare_reason = flare_reason

    db.commit()
    db.refresh(log)

    # Every review this check-in raises is recorded by the review owner
    # (app.services.checkin_review): one durable row per (day, review code) that
    # keeps its triggering value and the care-team notice outcome, committed with
    # the notice. A notice is sent only for new information.
    from app.services.checkin_review import message_dispatch, raise_review, router_dispatch

    # Legacy alert check (backward compatibility): an explicit report of swelling,
    # feeling unsafe or "something wrong" reaches the assigned clinician as an
    # ALERT message.
    should_alert, alert_type = log.triggers_alert()
    if should_alert:
        raise_review(
            db,
            log,
            review_code=alert_type,
            dispatch=message_dispatch(
                db,
                patient_id=patient.id,
                clinic_id=clinic_id,
                sender_user_id=current_user.id,
                content=f"ALERT: {alert_type}",
                trigger_type=alert_type,
            ),
        )

    # v6.2-D1: Run SafetyMonitor analysis after commit
    try:
        from app.services.safety_monitor import SafetyMonitor

        _monitor = SafetyMonitor(db)
        # S9: the fatigue word is no longer mapped onto an invented 0-10 number;
        # SafetyMonitor applies no fatigue cut-off (it judges pain against the
        # patient's own plan threshold), so the level is passed as reported.
        # The score as reported (None when the patient gave none): a missing
        # score is not a pain of 0.
        _safety_assessment = _monitor.check_exercise_safety(
            patient_id=patient.id,
            pain_level=log.pain_score,
            fatigue_level=log.fatigue_level,
            exercise_type="daily_checkin",
        )
        if _safety_assessment.get("escalate"):
            # Pain above the patient's own threshold, or a score that cannot be
            # judged because no threshold is recorded (never "within limits").
            raise_review(
                db,
                log,
                review_code=_safety_assessment.get("code"),
                trigger_pain_score=log.pain_score,
                dispatch=router_dispatch(
                    db,
                    patient=patient,
                    pain_score=log.pain_score,
                    detail=", ".join(_safety_assessment.get("warnings", []) or []),
                ),
            )
    except Exception as _sm_err:
        # A SafetyMonitor failure accepts the check-in without a review: a missed
        # clinical notice, so ERROR with its stack, never silent (7bb553e3).
        logger.exception("[Checkin] SafetyMonitor failed (non-fatal): %s", _sm_err)
        db.rollback()

    # The review / care-team notice state, projected from durable records by
    # the same function every read uses, so the answer cannot differ later.
    from app.services.checkin_review import checkin_review

    db.refresh(log)
    action = checkin_review(db, log)

    return CheckInResponse(
        id=log.id,
        log_date=log.log_date,
        pain_score=log.pain_score,
        fatigue_level=log.fatigue_level,
        has_swelling=log.has_swelling,
        something_wrong=log.something_wrong,
        tasks_completed=log.tasks_completed,
        tasks_assigned=log.tasks_assigned,
        completion_rate=log.completion_rate,
        alert_triggered=log.alert_triggered,
        flare_type=log.flare_type,
        flare_reason=log.flare_reason,
        recommended_action=action,
        created_at=log.created_at,
    )


@router.post("/something-wrong", response_model=SomethingWrongResponse)
async def report_something_wrong(
    report: SomethingWrong,
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Record an explicit concern and alert every assigned clinician, with a push."""

    def _record():
        patient = (
            db.query(Patient)
            .filter(Patient.user_id == current_user.id, Patient.clinic_id == clinic_id)
            .first()
        )
        if not patient:
            raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

        today = clinic_today()
        from app.services.daily_log_repo import get_or_create_daily_log

        log = get_or_create_daily_log(db, patient.id, today)

        log.something_wrong = True
        log.something_wrong_description = report.description
        log.flare_type = None
        log.flare_reason = None
        log.alert_type = "patient_reported_concern"
        db.commit()
        db.refresh(log)

        # Every explicit report is new information: its ALERT message is staged, and
        # every press raises a critical notice to the care team whose outcome is
        # recorded on the durable review the reads project.
        from app.services.checkin_review import (
            checkin_review,
            raise_review,
            router_dispatch,
            stage_clinician_alert_message,
        )

        pushes: list = []
        stage_clinician_alert_message(
            db,
            patient_id=patient.id,
            clinic_id=clinic_id,
            sender_user_id=current_user.id,
            content=f"Patient-reported concern requires review: {report.description}",
            trigger_type="patient_reported_concern",
            trigger_id=log.id,
        )
        raise_review(
            db,
            log,
            review_code="patient_reported_concern",
            explicit_report=True,
            dispatch=router_dispatch(
                db,
                patient=patient,
                pain_score=None,
                detail=report.description,
                # Per press, not per review: two SOS presses are two notices.
                dedup_ref_key=f"sos:{log.id}:{datetime.now(timezone.utc).isoformat()}",
                pushes=pushes,
            ),
        )
        db.refresh(log)
        concern = next(
            (r for r in checkin_review(db, log)["reviews"] if r["review_code"] == "patient_reported_concern"),
            None,
        )
        alert_sent = bool(concern and concern["clinician_notify"] is True)
        db.commit()  # end the read: no connection is held across the provider round trip
        return alert_sent, pushes

    # The database work runs off the event loop; the prepared pushes are sent
    # only after the review, its notices and the ALERT message have committed,
    # as `notify_async` does. A failed push leaves the persisted notice (and its
    # escalation clock) in place, so it never changes `alert_sent`.
    alert_sent, pushes = await db_in_thread(_record)
    if pushes:
        from app.services.notification_push_delivery import deliver_prepared_pushes

        try:
            delivered = await deliver_prepared_pushes(db.get_bind(), pushes)
            if delivered["errors"]:
                logger.error("SOS push delivery errors: %s", delivered["errors"])
        except Exception:
            logger.exception("SOS push delivery failed; the notices stay for the sweep")

    return {
        "message": (
            "Your concern was recorded and sent to your assigned clinician."
            if alert_sent
            else "Your concern was recorded, but no assigned clinician alert could be sent."
        ),
        "alert_sent": alert_sent,
        "flare_type": None,
        "action": "No automatic treatment change was made; follow your approved safety instructions.",
    }


@router.get("/history", response_model=List[CheckInResponse])
def get_history(
    days: int = 30,
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get check-in history."""
    patient = (
        db.query(Patient)
        .filter(Patient.user_id == current_user.id, Patient.clinic_id == clinic_id)
        .first()
    )
    if not patient:
        return []

    since = clinic_today() - timedelta(days=days)
    logs = (
        db.query(DailyLog)
        .filter(DailyLog.patient_id == patient.id, DailyLog.log_date >= since)
        .order_by(DailyLog.log_date.desc())
        .all()
    )

    from app.services.checkin_review import checkin_reviews

    reviews = checkin_reviews(db, logs)
    return [
        CheckInResponse(
            id=l.id,
            log_date=l.log_date,
            pain_score=l.pain_score,
            fatigue_level=l.fatigue_level,
            has_swelling=l.has_swelling,
            something_wrong=l.something_wrong,
            tasks_completed=l.tasks_completed,
            tasks_assigned=l.tasks_assigned,
            completion_rate=l.completion_rate,
            alert_triggered=l.alert_triggered,
            flare_type=l.flare_type,
            recommended_action=reviews[l.id],
            created_at=l.created_at,
        )
        for l in logs
    ]


@router.get("/today", response_model=TodayCheckinResponse)
def get_today(
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get today's check-in status."""
    patient = (
        db.query(Patient)
        .filter(Patient.user_id == current_user.id, Patient.clinic_id == clinic_id)
        .first()
    )
    if not patient:
        return {"has_checked_in": False, "streak": 0}

    log = (
        db.query(DailyLog)
        .filter(DailyLog.patient_id == patient.id, DailyLog.log_date == clinic_today())
        .first()
    )

    # "Checked in" is a submitted check-in, not the day row: other paths
    # (exercise-pain review, SOS, vitals) create that row too.
    from app.services.daily_log_repo import checkin_submitted

    streak = 0
    check_date = clinic_today()
    while checkin_submitted(db, patient.id, check_date):
        streak += 1
        check_date -= timedelta(days=1)

    response = {"has_checked_in": streak > 0, "streak": streak}

    if log:
        # TodayCheckinResponse declares these; populate them from the log so the
        # "today's check-in" view shows what the patient actually logged (they were
        # always null before), and keep the flare warning the handler computes.
        response["pain_score"] = log.pain_score
        response["fatigue_level"] = log.fatigue_level
        response["mood_score"] = log.mood_score
        response["notes"] = log.notes
        response["log_date"] = log.log_date.isoformat() if log.log_date else None
        response["flare_type"] = log.flare_type
        from app.services.checkin_review import checkin_review

        response["recommended_action"] = checkin_review(db, log)

    return response


@router.get("/pending", response_model=List[PendingCheckinItem])
def get_pending_checkins(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Get today's check-ins needing attention (for nurse/doctor dashboard).
    Returns check-ins explicitly marked as needing attention.
    Flutter nurse_home_screen.dart expects: List[{...}]
    """
    if current_user.role not in ("nurse", "doctor"):
        # The system admin is refused: a flagged check-in is clinical content.
        raise HTTPException(status_code=403, detail="Not authorized")

    today = clinic_today()
    query = db.query(DailyLog).filter(
        DailyLog.log_date == today,
    )

    # For doctors, filter to their patients only
    if current_user.role == "doctor":
        patient_ids = [
            r.patient_id
            for r in db.query(DoctorPatient)
            .filter(active_assignment_filter(doctor_id=current_user.id, clinic_id=clinic_id))
            .all()
        ]
        query = query.filter(DailyLog.patient_id.in_(patient_ids))
    elif current_user.role == "nurse":
        patient_ids = [p.id for p in db.query(Patient).filter(Patient.clinic_id == clinic_id).all()]
        query = query.filter(DailyLog.patient_id.in_(patient_ids))

    # Only explicit patient/plan-derived flags enter the queue. Raw pain values
    # are evidence, not an application-owned queue threshold.
    from sqlalchemy import or_

    query = query.filter(
        or_(
            DailyLog.something_wrong == True,
            DailyLog.alert_triggered == True,
        )
    )

    logs = query.order_by(DailyLog.created_at.desc()).all()

    return [
        {
            "id": l.id,
            "patient_id": l.patient_id,
            "log_date": l.log_date.isoformat(),
            "pain_score": l.pain_score,
            "something_wrong": l.something_wrong,
            "alert_triggered": l.alert_triggered,
            "flare_type": l.flare_type,
            "created_at": l.created_at.isoformat() if l.created_at else None,
        }
        for l in logs
    ]


@router.get("/patient/{patient_id}", response_model=List[CheckInResponse])
def get_patient_checkins(
    patient_id: int,
    days: int = 30,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """View patient's check-ins (doctor)."""
    rel = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(
                doctor_id=current_user.id, patient_id=patient_id, clinic_id=clinic_id
            ),
        )
        .first()
    )

    if not rel:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

    since = clinic_today() - timedelta(days=days)
    logs = (
        db.query(DailyLog)
        .filter(DailyLog.patient_id == patient_id, DailyLog.log_date >= since)
        .order_by(DailyLog.log_date.desc())
        .all()
    )

    from app.services.checkin_review import checkin_reviews

    reviews = checkin_reviews(db, logs)
    return [
        CheckInResponse(
            id=l.id,
            log_date=l.log_date,
            pain_score=l.pain_score,
            fatigue_level=l.fatigue_level,
            has_swelling=l.has_swelling,
            something_wrong=l.something_wrong,
            tasks_completed=l.tasks_completed,
            tasks_assigned=l.tasks_assigned,
            completion_rate=l.completion_rate,
            alert_triggered=l.alert_triggered,
            flare_type=l.flare_type,
            recommended_action=reviews[l.id],
            created_at=l.created_at,
        )
        for l in logs
    ]
