"""
# NOTIF-SYSTEM-v1
Patient Feedback Processing Endpoint
=====================================
Records daily patient feedback and routes explicit reported concerns for review.
No prescription changes are inferred without a clinician-approved structured policy.
"""

from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any
from datetime import date, datetime, timedelta
from enum import Enum
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.api.deps import get_current_user, get_current_clinic_id, require_role
from app.api.deps.patient_access import assert_patient_access
from app.models.user import User
from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan
from app.models.daily_log import DailyLog
from app.core.messages import get_message, MessageKey

from app.schemas.responses import (
    FeedbackHistoryResponse,
    FeedbackTrendsResponse,
)

import logging  # v6.4-FIX-10

logger = logging.getLogger(__name__)

router = APIRouter()


class PainLevel(str, Enum):
    NONE = "none"
    MILD = "mild"
    MODERATE = "moderate"
    SEVERE = "severe"


class FatigueLevel(str, Enum):
    NONE = "none"
    MILD = "mild"
    MODERATE = "moderate"
    SEVERE = "severe"


class AdjustmentType(str, Enum):
    PROGRESS = "progress"
    MAINTAIN = "maintain"
    REGRESS = "regress"
    PAUSE = "pause"
    DOCTOR_REVIEW = "doctor_review"


class DailyFeedbackInput(BaseModel):
    """Complete daily feedback from patient"""

    plan_id: int
    session_date: str = Field(default_factory=lambda: date.today().isoformat())

    tasks_attempted: int
    tasks_completed: int
    tasks_skipped: List[str] = []
    skip_reasons: Optional[Dict[str, str]] = None

    pain_score_before: Optional[int] = Field(None, ge=0, le=10)
    pain_score_during: Optional[int] = Field(None, ge=0, le=10)
    pain_score_after: Optional[int] = Field(None, ge=0, le=10)
    pain_location: Optional[str] = None
    pain_character: Optional[str] = None

    dizziness: bool = False
    chest_discomfort: bool = False
    shortness_of_breath: bool = False
    palpitations: bool = False
    nausea: bool = False
    excessive_sweating: bool = False

    fatigue_level: FatigueLevel = FatigueLevel.NONE
    needed_extra_rest: bool = False

    fell: bool = False
    nearly_fell: bool = False
    injury_occurred: bool = False
    injury_description: Optional[str] = None

    overall_difficulty: Optional[int] = Field(None, ge=1, le=10)
    mood_after: Optional[str] = None
    comments: Optional[str] = None


class FeedbackAnalysisResult(BaseModel):
    """Analysis result from feedback processing"""

    feedback_id: str
    session_date: str
    red_flags: List[str]
    needs_immediate_attention: bool
    needs_doctor_review: bool
    adjustment_type: AdjustmentType
    adjustment_reasons: List[str]
    specific_adjustments: Dict[str, Any]
    patient_message: str
    doctor_alert: Optional[str] = None
    next_session_intensity: str
    next_session_volume_change: str


def analyze_feedback(feedback: DailyFeedbackInput) -> FeedbackAnalysisResult:
    """Preserve explicit reports while withholding unapproved clinical inference."""
    reported_concerns = []
    if feedback.dizziness:
        reported_concerns.append("DIZZINESS_REPORTED")
    if feedback.chest_discomfort:
        reported_concerns.append("CHEST_DISCOMFORT_REPORTED")
    if feedback.shortness_of_breath:
        reported_concerns.append("SHORTNESS_OF_BREATH_REPORTED")
    if feedback.palpitations:
        reported_concerns.append("PALPITATIONS_REPORTED")
    if feedback.nausea:
        reported_concerns.append("NAUSEA_REPORTED")
    if feedback.excessive_sweating:
        reported_concerns.append("EXCESSIVE_SWEATING_REPORTED")
    if feedback.fell:
        reported_concerns.append("FALL_REPORTED")
    if feedback.nearly_fell:
        reported_concerns.append("NEAR_FALL_REPORTED")
    if feedback.injury_occurred:
        reported_concerns.append("INJURY_REPORTED")

    needs_doctor = bool(reported_concerns)
    adjustment_type = AdjustmentType.DOCTOR_REVIEW if needs_doctor else AdjustmentType.MAINTAIN
    adjustment_reasons = (
        ["Clinician review required; no approved automated feedback policy is configured."]
        if needs_doctor
        else []
    )
    # What happened to the care-team notice is not known here: the endpoint
    # appends the outcome sentence (care_team_notice) after the router answered.
    patient_message = "Your feedback was recorded. No automatic treatment change was made."
    doctor_alert = (
        "Patient-reported concerns require clinician review: " + ", ".join(reported_concerns)
        if needs_doctor
        else None
    )

    return FeedbackAnalysisResult(
        feedback_id=f"fb_{feedback.plan_id}_{feedback.session_date}",
        session_date=feedback.session_date,
        red_flags=reported_concerns,
        needs_immediate_attention=False,
        needs_doctor_review=needs_doctor,
        adjustment_type=adjustment_type,
        adjustment_reasons=adjustment_reasons,
        specific_adjustments={},
        patient_message=patient_message,
        doctor_alert=doctor_alert,
        next_session_intensity="maintain",
        next_session_volume_change="maintain",
    )


@router.post("/feedback/process", response_model=FeedbackAnalysisResult)
def process_patient_feedback(
    feedback: DailyFeedbackInput,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("patient")),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Process patient's daily feedback and determine plan adjustments."""

    patient = (
        db.query(Patient)
        .filter(Patient.user_id == current_user.id, Patient.clinic_id == clinic_id)
        .first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

    plan = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.id == feedback.plan_id,
            RehabPlan.patient_id == patient.id,
            RehabPlan.clinic_id == clinic_id,
        )
        .first()
    )
    if not plan:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PLAN_NOT_FOUND))
    patient_id = patient.id

    # Analyze feedback
    result = analyze_feedback(feedback)

    # Save feedback to DailyLog. DailyLog is patient-scoped (no plan_id) and does
    # not have per-symptom columns (dizziness/chest_pain/shortness_of_breath/fell)
    # or a string adjustment column; map to the real schema without losing data:
    #  - individual red flags -> something_wrong (+ description) + felt_safe
    #  - tasks_attempted       -> tasks_assigned
    # Prescription state is never inferred from unstructured feedback.
    reported_concerns = [concern.lower() for concern in result.red_flags]
    daily_log = DailyLog(
        patient_id=patient_id,
        log_date=datetime.strptime(feedback.session_date, "%Y-%m-%d").date(),
        pain_score=feedback.pain_score_after or feedback.pain_score_during,
        fatigue_level=feedback.fatigue_level.value,
        tasks_completed=feedback.tasks_completed,
        tasks_assigned=feedback.tasks_attempted,
        notes=feedback.comments,
        something_wrong=bool(reported_concerns),
        something_wrong_description=(", ".join(reported_concerns) if reported_concerns else None),
        felt_safe=not reported_concerns,
        auto_regression_triggered=False,
        flare_reason=None,
    )
    db.add(daily_log)

    if result.needs_doctor_review and result.doctor_alert:
        from app.services.care_team_notice import notify_care_team, patient_message

        # The patient is told what the router reported for this notice, never
        # an assumed "your care team has been notified" (care_team_notice).
        care_team = notify_care_team(
            db,
            "patient_alert",
            patient_id=patient_id,
            template_key="patient_alert",
            template_params={
                "patient_id": patient_id,
                "patient_name": f"#{patient_id}",
                "kind": "reported_concern",
                "detail": result.doctor_alert,
            },
            severity="normal",
        )
        # This endpoint's patient_message is English (its existing contract); the
        # outcome sentence is rendered in the same language, never mixed.
        result.patient_message = f"{result.patient_message} {patient_message(care_team, 'en')}"

    # ─── NOTIF-SYSTEM: Patient escalation suggestion for adverse feedback ───
    if result.needs_immediate_attention:
        try:
            from app.services.notification_router import notify as _esc_notify

            _esc_notify(
                db,
                "escalation_suggestion",
                patient_id=patient_id,
                template_key="escalation_needed",
                template_params={},
                severity="high",
            )
        except Exception:
            logger.exception("[Feedback] patient escalation notice dispatch failed")

    db.commit()

    return result


@router.get("/feedback/history/{plan_id}", response_model=FeedbackHistoryResponse)
def get_feedback_history(
    plan_id: int,
    days: int = 7,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get patient's feedback history for trend analysis."""

    # Verify access
    plan = (
        db.query(RehabPlan)
        .filter(RehabPlan.id == plan_id, RehabPlan.clinic_id == clinic_id)
        .first()
    )
    if not plan:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PLAN_NOT_FOUND))

    # Ownership/tenant guard for EVERY role — a clinic-scoped plan fetch is not
    # access control. Bind the plan's patient to the caller via the canonical
    # guard (patient->self, doctor->active assignment, nurse->visit,
    # caregiver->link, clinic_admin->in-clinic, admin->all). Previously this
    # only checked the patient role, leaving nurse/caregiver/unassigned-doctor
    # able to read any plan's feedback in the clinic (IDOR).
    assert_patient_access(db, current_user, plan.patient_id, clinic_id)

    # DailyLog is keyed to the PATIENT, not the plan (it has no plan_id column);
    # relate the plan's feedback via its patient. tasks_assigned is the real
    # "assigned" count (there is no tasks_total column).
    since_date = date.today() - timedelta(days=days)
    logs = (
        db.query(DailyLog)
        .filter(DailyLog.patient_id == plan.patient_id, DailyLog.log_date >= since_date)
        .order_by(DailyLog.log_date.desc())
        .all()
    )

    # Calculate averages
    pain_scores = [l.pain_score for l in logs if l.pain_score is not None]
    completion_rates = [
        l.tasks_completed / l.tasks_assigned * 100
        for l in logs
        if l.tasks_assigned and l.tasks_assigned > 0
    ]

    avg_pain = sum(pain_scores) / len(pain_scores) if pain_scores else None
    avg_completion = sum(completion_rates) / len(completion_rates) if completion_rates else None

    # A direction or significance threshold is clinical policy. Preserve the
    # measurements, but do not infer improvement/deterioration without the
    # patient's approved structured monitoring policy.
    trend = "clinician_review_required" if pain_scores else "insufficient_data"

    return {
        "plan_id": plan_id,
        "period_days": days,
        "feedback_count": len(logs),
        "average_pain": round(avg_pain, 1) if avg_pain is not None else None,
        "average_completion": (round(avg_completion, 1) if avg_completion is not None else None),
        "trend": trend,
        "feedbacks": [
            {
                "date": l.log_date.isoformat(),
                "pain_score": l.pain_score,
                "tasks_completed": l.tasks_completed,
                "tasks_total": l.tasks_assigned,
                "adjustment": l.flare_type,
            }
            for l in logs
        ],
    }


@router.get("/feedback/trends/{plan_id}", response_model=FeedbackTrendsResponse)
def get_feedback_trends(
    plan_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Analyze trends in patient feedback for doctor dashboard."""

    plan = (
        db.query(RehabPlan)
        .filter(RehabPlan.id == plan_id, RehabPlan.clinic_id == clinic_id)
        .first()
    )
    if not plan:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PLAN_NOT_FOUND))

    # Ownership/tenant guard for EVERY role. This handler previously had NO
    # ownership check at all (clinic scoping only), so any authenticated user in
    # the clinic could read another patient's pain/red-flag/completion trends by
    # enumerating plan_id (IDOR). Bind the plan's patient to the caller.
    assert_patient_access(db, current_user, plan.patient_id, clinic_id)

    # Get last 7 days of logs for the plan's patient (DailyLog has no plan_id).
    since_date = date.today() - timedelta(days=7)
    logs = (
        db.query(DailyLog)
        .filter(DailyLog.patient_id == plan.patient_id, DailyLog.log_date >= since_date)
        .all()
    )

    # Calculate trends (tasks_assigned is the real assigned-count column)
    pain_scores = [l.pain_score for l in logs if l.pain_score is not None]
    completion_rates = [
        l.tasks_completed / l.tasks_assigned * 100
        for l in logs
        if l.tasks_assigned and l.tasks_assigned > 0
    ]
    # auto_regression_triggered is the recorded plan adjustment on the daily log;
    # the schema does not track auto-progressions, so progression_count is 0 here.
    regression_count = sum(1 for l in logs if l.auto_regression_triggered)
    progression_count = 0

    # Red flags: patient-reported concern, a triggered alert, or an explicitly
    # unsafe day (the old chest_pain/fell/shortness_of_breath columns don't exist).
    red_flag_count = sum(
        1 for l in logs if l.something_wrong or l.alert_triggered or (l.felt_safe is False)
    )

    pain_trend = "clinician_review_required" if pain_scores else "insufficient_data"
    completion_trend = "clinician_review_required" if completion_rates else "insufficient_data"
    fatigue_values_present = any(l.fatigue_level is not None for l in logs)
    fatigue_trend = "clinician_review_required" if fatigue_values_present else "insufficient_data"
    recommendation = (
        "Clinician review required; no approved trend evaluation policy is configured."
        if logs
        else "No feedback data available for review."
    )

    return {
        "plan_id": plan_id,
        "pain_trend": pain_trend,
        "completion_trend": completion_trend,
        "fatigue_trend": fatigue_trend,
        "red_flag_count_7d": red_flag_count,
        "regression_count_7d": regression_count,
        "progression_count_7d": progression_count,
        "recommendation": recommendation,
    }
