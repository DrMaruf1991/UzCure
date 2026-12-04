"""
Outcome Tracking API Endpoints
==============================
Clinical outcome assessments and progress tracking.
Created: v0.7.2
"""

from datetime import datetime, timedelta, timezone
from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session
from sqlalchemy import func, cast, Date, case

from app.db.database import get_db
from app.api.deps import get_current_user, get_current_clinic_id
from app.api.deps.tenant import get_active_patient_enrollment
from app.models.outcome_tracking import OutcomeAssessment, ComplianceLog, ProgressSnapshot
from app.models.patient import Patient
from app.models.daily_task import DailyTask
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.core.messages import get_message, MessageKey

from app.schemas.responses import (
    OutcomeSummaryResponse,
    ChartDataResponse,
    ComplianceResponse,
    ProgressSnapshotCreatedResponse,
    StatusWithIdResponse,
)


router = APIRouter()

OUTCOME_SUMMARY_PERIOD_DAYS = 7


def _task_is_completed(task: DailyTask) -> bool:
    """Determine task completion using status field (is_completed column does not exist)."""
    return (task.status or "").lower() == "completed"


# A move is called improving or worsening only once it is at least this share of
# the instrument's range. This is NOT a new clinical claim: it is the same +/-1
# this endpoint has always applied, expressed as a proportion so that it means
# the same thing on every scale. On a 0-10 NPRS it is still exactly 1 point, near
# the accepted clinically important difference. On a 0-100 scale the old fixed 1
# was noise, and reported noise as recovery.
PAIN_TREND_MIN_SHARE_OF_SCALE = 0.10

# An instrument that never declared its range gets the historical constant back,
# because a proportion of an unknown range is not a number.
PAIN_TREND_THRESHOLD_WITHOUT_A_SCALE = 1.0


def _pain_trend_threshold(score_max: float | None) -> float:
    """The smallest week-over-week move worth a direction, in the instrument's units."""
    if not score_max or score_max <= 0:
        return PAIN_TREND_THRESHOLD_WITHOUT_A_SCALE
    return score_max * PAIN_TREND_MIN_SHARE_OF_SCALE


def _pain_trend(
    this_week: float | None, last_week: float | None, score_max: float | None = None
) -> str | None:
    """Week-over-week pain direction, or None when either week has no assessment.

    A trend needs two measured weeks. The handler used to start from "stable" and
    test `if this_week and last_week`, so a patient with no pain data was told
    their pain was stable, and a measured average of 0/10 counted as missing
    (pain 3 -> 0 was reported stable, not improving).

    THE THRESHOLD IS A SHARE OF THE SCALE, not a constant. It was a fixed +/-1 on
    the raw difference, applied identically to a 0-10 and a 0-100 instrument: on
    the first, 1 point is about the smallest change a patient can report; on the
    second it is noise. A 2-point move on a 0-100 scale was reported as
    improvement. `score_max` comes from the assessment the average was computed
    over, so the threshold and the number it judges share an instrument.
    """
    if this_week is None or last_week is None:
        return None
    threshold = _pain_trend_threshold(score_max)
    diff = this_week - last_week
    if diff < -threshold:
        return "improving"
    if diff > threshold:
        return "worsening"
    return "stable"


def _latest_assessment(db: Session, patient_id: int, assessment_type: str):
    """The most recent assessment of one type, with a deterministic tie-break.

    `id` breaking a tie on `assessed_at` is not cosmetic here: two assessments can
    carry the same timestamp, and for pain THIS ROW DECIDES WHICH INSTRUMENT the
    averages below are computed on. Without the tie-break two identical requests
    could report the same patient on two different scales.
    """
    return (
        db.query(OutcomeAssessment)
        .filter(
            OutcomeAssessment.patient_id == patient_id,
            OutcomeAssessment.assessment_type == assessment_type,
        )
        .order_by(OutcomeAssessment.assessed_at.desc(), OutcomeAssessment.id.desc())
        .first()
    )


def _pain_on_one_instrument(patient_id: int, instrument, since, before=None) -> list:
    """Filters selecting one patient's pain, in one window, on ONE INSTRUMENT.

    THE ONE definition, because two surfaces average this and both were wrong the
    same way. `assessment_type == "pain"` was the whole filter, and it does not
    name a scale: `assessment_tool` is nullable free text and `score_max` is
    nullable, so the same patient's pain recorded as 7/10 and 70/100 averaged to
    38.5 -- a score on neither instrument. `create_progress_snapshot` then WROTE
    that number to progress_snapshots, where it cannot be recomputed.

    `instrument` is the patient's most recent pain assessment, which is the same
    row the summary already reports as their pain, so the number and the scale
    printed beside it finally come from one place. A patient who changed
    instruments mid-comparison has no reading on the current one for the earlier
    week, and gets trend None -- correct, because the two weeks are not comparable.
    """
    conditions = [
        OutcomeAssessment.patient_id == patient_id,
        OutcomeAssessment.assessment_type == "pain",
        OutcomeAssessment.assessed_at >= since,
    ]
    if before is not None:
        conditions.append(OutcomeAssessment.assessed_at < before)
    if instrument is not None:
        conditions.append(OutcomeAssessment.assessment_tool == instrument.assessment_tool)
        conditions.append(OutcomeAssessment.score_max == instrument.score_max)
    return conditions


def _compliance_rate(completed: int, total: int) -> Optional[float]:
    """Adherence as a percentage, or None when nothing was scheduled.

    No scheduled task is no adherence measurement: None, never 0. A 0 here was
    rendered to the patient as "Adherence 0%" when nothing had been scheduled.

    THE ONE definition, because there are three surfaces and they disagreed.
    The patient's own summary was repaired and its two siblings were not, so a
    patient was shown "not measured" for a week in which their doctor, reading
    the same week, was shown 0% -- and `create_progress_snapshot` wrote that 0
    into `progress_snapshots`, where it is indistinguishable ever after from a
    patient who completed none of the work they were actually given.
    """
    return round(completed / total * 100, 1) if total > 0 else None


def _compliance_summary(completed: int, total: int, period_days: int) -> dict:
    """Return a structured period plus the legacy display field for old clients."""
    return {
        "rate": _compliance_rate(completed, total),
        "completed": completed,
        "total": total,
        "period_days": period_days,
        "period": f"{period_days} days",
    }


def verify_doctor_patient_access(db: Session, doctor_id: int, patient_id: int, clinic_id: int):
    """Verify doctor has access to patient. Raises 403 if not authorized."""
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
            status_code=403, detail=get_message(MessageKey.NOT_AUTHORIZED_PATIENT_VIEW)
        )
    return assignment


class OutcomeAssessmentCreate(BaseModel):
    assessment_type: str
    assessment_tool: Optional[str] = None
    score_value: float
    score_max: Optional[float] = None
    score_unit: Optional[str] = None
    body_region: Optional[str] = None
    side: Optional[str] = None
    notes: Optional[str] = None


class OutcomeAssessmentResponse(BaseModel):
    id: int
    patient_id: int
    assessment_type: str
    assessment_tool: Optional[str]
    score_value: float
    score_max: Optional[float]
    score_unit: Optional[str]
    body_region: Optional[str]
    side: Optional[str]
    notes: Optional[str]
    assessed_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ProgressSnapshotResponse(BaseModel):
    id: int
    week_number: int
    phase_number: Optional[int]
    exercises_prescribed: int
    exercises_completed: int
    compliance_rate: float
    avg_pain_score: Optional[float]
    pain_trend: Optional[str]
    doctor_rating: Optional[str]
    snapshot_date: datetime

    model_config = ConfigDict(from_attributes=True)


@router.get("/my/summary", response_model=OutcomeSummaryResponse)
def get_my_outcome_summary(
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user=Depends(get_current_user),
):
    user_id = current_user.id
    role = current_user.role

    if role != "patient":
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.ONLY_PATIENTS_CAN_ACCESS)
        )

    patient = get_active_patient_enrollment(db, int(user_id), clinic_id)
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PROFILE_NOT_FOUND))

    latest_assessments = {}
    pain_instrument = None
    for assessment_type in ["pain", "rom", "strength", "function", "quality_of_life"]:
        assessment = _latest_assessment(db, patient.id, assessment_type)

        if assessment:
            if assessment_type == "pain":
                # The same row, not a second lookup: the instrument the averages
                # below are computed on IS the one reported here.
                pain_instrument = assessment
            latest_assessments[assessment_type] = {
                "score_value": assessment.score_value,
                "score_max": assessment.score_max,
                "score_unit": assessment.score_unit,
                "body_region": assessment.body_region,
                "assessed_at": assessment.assessed_at.isoformat(),
                "tool": assessment.assessment_tool,
            }

    week_ago = datetime.now(timezone.utc) - timedelta(days=7)
    recent_tasks = (
        db.query(DailyTask)
        .filter(DailyTask.patient_id == patient.id, DailyTask.scheduled_date >= week_ago)
        .all()
    )

    completed = sum(1 for t in recent_tasks if _task_is_completed(t))
    total = len(recent_tasks)

    two_weeks_ago = datetime.now(timezone.utc) - timedelta(days=14)

    this_week_pain = (
        db.query(func.avg(OutcomeAssessment.score_value))
        .filter(*_pain_on_one_instrument(patient.id, pain_instrument, week_ago))
        .scalar()
    )

    last_week_pain = (
        db.query(func.avg(OutcomeAssessment.score_value))
        .filter(
            *_pain_on_one_instrument(patient.id, pain_instrument, two_weeks_ago, week_ago)
        )
        .scalar()
    )

    pain_trend = _pain_trend(
        this_week_pain,
        last_week_pain,
        pain_instrument.score_max if pain_instrument else None,
    )

    return {
        "patient_id": patient.id,
        "assessments": latest_assessments,
        "compliance": _compliance_summary(
            completed=completed,
            total=total,
            period_days=OUTCOME_SUMMARY_PERIOD_DAYS,
        ),
        "trends": {
            "pain": pain_trend,
            # `is not None`, never a truth test: an average of exactly 0.0 is falsy, and a
            # patient whose pain reached zero is the best outcome the instrument can record,
            # not a missing reading. Same bug _pain_trend() above was fixed for.
            "avg_pain_this_week": round(this_week_pain, 1) if this_week_pain is not None else None,
            "avg_pain_last_week": round(last_week_pain, 1) if last_week_pain is not None else None,
        },
    }


@router.get("/my/assessments", response_model=List[OutcomeAssessmentResponse])
def get_my_assessments(
    assessment_type: Optional[str] = None,
    limit: int = 20,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user=Depends(get_current_user),
):
    user_id = current_user.id
    role = current_user.role

    if role != "patient":
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.ONLY_PATIENTS_CAN_ACCESS)
        )

    patient = get_active_patient_enrollment(db, int(user_id), clinic_id)
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PROFILE_NOT_FOUND))

    query = db.query(OutcomeAssessment).filter(OutcomeAssessment.patient_id == patient.id)

    if assessment_type:
        query = query.filter(OutcomeAssessment.assessment_type == assessment_type)

    assessments = query.order_by(OutcomeAssessment.assessed_at.desc()).limit(limit).all()

    return assessments


@router.get("/my/progress-history", response_model=List[ProgressSnapshotResponse])
def get_my_progress_history(
    limit: int = 12,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user=Depends(get_current_user),
):
    user_id = current_user.id
    role = current_user.role

    if role != "patient":
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.ONLY_PATIENTS_CAN_ACCESS)
        )

    patient = get_active_patient_enrollment(db, int(user_id), clinic_id)
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PROFILE_NOT_FOUND))

    snapshots = (
        db.query(ProgressSnapshot)
        .filter(ProgressSnapshot.patient_id == patient.id)
        .order_by(ProgressSnapshot.snapshot_date.desc())
        .limit(limit)
        .all()
    )

    return snapshots


@router.get("/my/chart-data", response_model=ChartDataResponse)
def get_chart_data(
    metric: str = Query(..., description="pain, compliance, strength"),
    days: int = 30,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user=Depends(get_current_user),
):
    user_id = current_user.id
    role = current_user.role

    if role != "patient":
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.ONLY_PATIENTS_CAN_ACCESS)
        )

    patient = get_active_patient_enrollment(db, int(user_id), clinic_id)
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PROFILE_NOT_FOUND))

    start_date = datetime.now(timezone.utc) - timedelta(days=days)

    if metric in ["pain", "strength", "rom", "function"]:
        assessments = (
            db.query(OutcomeAssessment)
            .filter(
                OutcomeAssessment.patient_id == patient.id,
                OutcomeAssessment.assessment_type == metric,
                OutcomeAssessment.assessed_at >= start_date,
            )
            .order_by(OutcomeAssessment.assessed_at.asc())
            .all()
        )

        return {
            "metric": metric,
            "unit": assessments[0].score_unit if assessments else None,
            "data": [
                {
                    "date": a.assessed_at.strftime("%Y-%m-%d"),
                    "value": a.score_value,
                    "max": a.score_max,
                }
                for a in assessments
            ],
        }

    elif metric == "compliance":
        compliance_data = (
            db.query(
                cast(DailyTask.scheduled_date, Date).label("date"),
                func.count(DailyTask.id).label("total"),
                func.sum(case((DailyTask.status == "completed", 1), else_=0)).label("completed"),
            )
            .filter(DailyTask.patient_id == patient.id, DailyTask.scheduled_date >= start_date)
            .group_by(cast(DailyTask.scheduled_date, Date))
            .all()
        )

        return {
            "metric": metric,
            "unit": "%",
            "data": [
                {
                    "date": str(row.date),
                    "value": round(row.completed / row.total * 100, 1) if row.total > 0 else 0,
                    "completed": row.completed,
                    "total": row.total,
                }
                for row in compliance_data
            ],
        }

    return {"error": "Invalid metric"}


@router.get("/patient/{patient_id}/summary", response_model=OutcomeSummaryResponse)
def get_patient_outcome_summary(
    patient_id: int,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user=Depends(get_current_user),
):
    role = current_user.role
    user_id = current_user.id

    if role != "doctor":
        raise HTTPException(status_code=403, detail=get_message(MessageKey.ONLY_DOCTORS_CAN_ACCESS))

    # SECURITY FIX: Verify doctor-patient relationship
    verify_doctor_patient_access(db, int(user_id), patient_id, clinic_id)

    patient = (
        db.query(Patient).filter(Patient.id == patient_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

    latest_assessments = {}
    for assessment_type in ["pain", "rom", "strength", "function", "quality_of_life"]:
        assessment = (
            db.query(OutcomeAssessment)
            .filter(
                OutcomeAssessment.patient_id == patient_id,
                OutcomeAssessment.assessment_type == assessment_type,
            )
            .order_by(OutcomeAssessment.assessed_at.desc())
            .first()
        )

        if assessment:
            latest_assessments[assessment_type] = {
                "score_value": assessment.score_value,
                "score_max": assessment.score_max,
                "score_unit": assessment.score_unit,
                "body_region": assessment.body_region,
                "assessed_at": assessment.assessed_at.isoformat(),
                "tool": assessment.assessment_tool,
            }

    week_ago = datetime.now(timezone.utc) - timedelta(days=7)
    recent_tasks = (
        db.query(DailyTask)
        .filter(DailyTask.patient_id == patient_id, DailyTask.scheduled_date >= week_ago)
        .all()
    )

    completed = sum(1 for t in recent_tasks if _task_is_completed(t))
    total = len(recent_tasks)

    return {
        "patient_id": patient_id,
        "assessments": latest_assessments,
        "compliance_rate": _compliance_rate(completed, total),
    }


@router.post("/patient/{patient_id}/assessments", response_model=StatusWithIdResponse)
def record_patient_assessment(
    patient_id: int,
    data: OutcomeAssessmentCreate,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user=Depends(get_current_user),
):
    user_id = current_user.id
    role = current_user.role

    if role != "doctor":
        raise HTTPException(status_code=403, detail=get_message(MessageKey.ONLY_DOCTORS_CAN_RECORD))

    # SECURITY FIX: Verify doctor-patient relationship
    verify_doctor_patient_access(db, int(user_id), patient_id, clinic_id)

    patient = (
        db.query(Patient).filter(Patient.id == patient_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

    assessment = OutcomeAssessment(
        patient_id=patient_id,
        assessed_by=int(user_id),
        assessment_type=data.assessment_type,
        assessment_tool=data.assessment_tool,
        score_value=data.score_value,
        score_max=data.score_max,
        score_unit=data.score_unit,
        body_region=data.body_region,
        side=data.side,
        notes=data.notes,
    )

    db.add(assessment)
    db.commit()
    db.refresh(assessment)

    return {
        "status": "recorded",
        "message": "Assessment recorded",
        "id": assessment.id,
    }


@router.post("/patient/{patient_id}/snapshot", response_model=ProgressSnapshotCreatedResponse)
def create_progress_snapshot(
    patient_id: int,
    week_number: int,
    phase_number: Optional[int] = None,
    doctor_rating: Optional[str] = None,
    doctor_notes: Optional[str] = None,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user=Depends(get_current_user),
):
    user_id = current_user.id
    role = current_user.role

    if role != "doctor":
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.ONLY_DOCTORS_CAN_SNAPSHOT)
        )

    # SECURITY FIX: Verify doctor-patient relationship
    verify_doctor_patient_access(db, int(user_id), patient_id, clinic_id)

    week_start = datetime.now(timezone.utc) - timedelta(days=7)
    tasks = (
        db.query(DailyTask)
        .filter(DailyTask.patient_id == patient_id, DailyTask.scheduled_date >= week_start)
        .all()
    )

    completed = sum(1 for t in tasks if _task_is_completed(t))
    total = len(tasks)

    # Same instrument rule as the patient's own summary, and it matters more here
    # because these two numbers are persisted. max() across scales is worse than
    # the average: it does not blend, it just returns whichever instrument has the
    # bigger numbers, so 20/100 (mild) outranks 9/10 (severe).
    pain_instrument = _latest_assessment(db, patient_id, "pain")
    pain_window = _pain_on_one_instrument(patient_id, pain_instrument, week_start)

    avg_pain = db.query(func.avg(OutcomeAssessment.score_value)).filter(*pain_window).scalar()
    max_pain = db.query(func.max(OutcomeAssessment.score_value)).filter(*pain_window).scalar()

    snapshot = ProgressSnapshot(
        patient_id=patient_id,
        week_number=week_number,
        phase_number=phase_number,
        exercises_prescribed=total,
        exercises_completed=completed,
        compliance_rate=_compliance_rate(completed, total),
        # `is not None`, never a truth test: an average of exactly 0.0 is falsy,
        # and a patient whose pain reached zero is the best outcome this
        # instrument can record, not a missing reading.
        avg_pain_score=round(avg_pain, 1) if avg_pain is not None else None,
        max_pain_score=max_pain,
        doctor_rating=doctor_rating,
        doctor_notes=doctor_notes,
    )

    db.add(snapshot)
    db.commit()
    db.refresh(snapshot)

    return {
        "status": "created",
        "id": snapshot.id,
        "message": "Progress snapshot created",
        "week_number": week_number,
        "compliance_rate": snapshot.compliance_rate,
    }


@router.get("/my/compliance", response_model=ComplianceResponse)
def get_my_compliance(
    days: int = 7,
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    current_user=Depends(get_current_user),
):
    user_id = current_user.id
    role = current_user.role

    if role != "patient":
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.ONLY_PATIENTS_CAN_ACCESS)
        )

    patient = get_active_patient_enrollment(db, int(user_id), clinic_id)
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PROFILE_NOT_FOUND))

    start_date = datetime.now(timezone.utc) - timedelta(days=days)

    logs = (
        db.query(ComplianceLog)
        .filter(ComplianceLog.patient_id == patient.id, ComplianceLog.scheduled_date >= start_date)
        .order_by(ComplianceLog.scheduled_date.desc())
        .all()
    )

    return {
        "logs": [
            {
                "id": log.id,
                "scheduled_date": log.scheduled_date.isoformat(),
                "exercise_name": log.exercise_name,
                "completed": log.completed,
                "completed_at": log.completed_at.isoformat() if log.completed_at else None,
                "pain_before": log.pain_before,
                "pain_after": log.pain_after,
                "difficulty_rating": log.difficulty_rating,
            }
            for log in logs
        ],
        "summary": {
            "total": len(logs),
            "completed": sum(1 for log in logs if log.completed),
            "rate": round(sum(1 for log in logs if log.completed) / len(logs) * 100, 1)
            if logs
            else 0,
        },
    }
