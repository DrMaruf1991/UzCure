"""
Triage API Endpoints - FIXED
============================
- Only patients can submit triage requests
- Proper role enforcement
"""

from datetime import timedelta

from app.core.clinic_time import clinic_today

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import case, func
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.api.deps import (
    get_current_user,
    require_verified_doctor,
    get_current_clinic_id,
    get_user_id_as_int,
)
from app.models.notification import Notification
from sqlalchemy import cast as _cast, Integer as _SAInteger
from app.models.daily_task import DailyTask
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.patient import Patient
from app.models.user import User

from app.schemas.responses import GenericEndpointResponse
from app.services import alert_compat as ac
from app.services.doctor_today import workflow_notice_clause


router = APIRouter()


# NO FAKE ACCEPTANCE (S9, fail-open). POST / answered "Triage request
# accepted" and GET /status "No active triage request" while nothing was
# stored, routed or shown to any clinician: a patient's symptom report was
# acknowledged and dropped. Neither has a caller (no web or mobile client;
# the mobile service never mounted this router). Symptoms are reported through
# /api/patient-symptoms, which records and routes them. Both answer 410 to
# every signed-in caller of any role (the answer discloses nothing, and a stale
# client learns the route is gone).
_TRIAGE_INTAKE_RETIRED = {
    "code": "TRIAGE_INTAKE_RETIRED",
    "message": "Report symptoms through /api/patient-symptoms; nothing is recorded here.",
}


@router.post("/", status_code=410)
def run_triage(current_user=Depends(get_current_user)):
    raise HTTPException(status_code=410, detail=_TRIAGE_INTAKE_RETIRED)


@router.get("/status", status_code=410)
def get_triage_status(current_user=Depends(get_current_user)):
    raise HTTPException(status_code=410, detail=_TRIAGE_INTAKE_RETIRED)


@router.get("/today", response_model=GenericEndpointResponse)
def get_doctor_today_triage(
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Doctor-facing triage summary used by doctor dashboard/mobile triage widgets.
    """
    doctor_id = get_user_id_as_int(current_user)
    today = clinic_today()
    window_start = today - timedelta(days=13)

    assigned = (
        db.query(DoctorPatient.patient_id, User.encrypted_full_name.label("name"))
        .join(Patient, Patient.id == DoctorPatient.patient_id)
        .outerjoin(User, User.id == Patient.user_id)
        .filter(
            active_assignment_filter(doctor_id=doctor_id, clinic_id=clinic_id),
            Patient.clinic_id == clinic_id,
            Patient.enrollment_status == "active",
        )
        .all()
    )
    patient_ids = [row.patient_id for row in assigned]
    patient_name_map = {
        row.patient_id: row.name or f"Patient #{row.patient_id}" for row in assigned
    }

    if not patient_ids:
        return {
            "date": today.isoformat(),
            "high_risk_count": 0,
            "non_adherent_count": None,
            "needs_review_count": 0,
            "open_alert_count": 0,
            "adherence_concerns": [],
            "adherence_risks": [],
            "alerts_to_review": [],
        }

    adherence_rows = (
        db.query(
            DailyTask.patient_id.label("patient_id"),
            func.count(DailyTask.id).label("total"),
            func.sum(case((DailyTask.status == "completed", 1), else_=0)).label("completed"),
        )
        .filter(
            DailyTask.patient_id.in_(patient_ids),
            DailyTask.scheduled_date >= window_start,
        )
        .group_by(DailyTask.patient_id)
        .all()
    )

    # S9 (P2/P6): adherence is reported as the measured fact for every patient with
    # tasks in the window, never classified. The fixed cut-offs (below 70% a "concern",
    # below 40% "high" severity, which also raised high_risk_count and
    # non_adherent_count) were a hardcoded clinical rule: what completion rate puts a
    # patient at risk is a clinical judgement this path has no case or evidence for.
    # The doctor sees every rate, lowest first; risk counts come from alerts only.
    adherence_concerns = []
    for row in adherence_rows:
        total = int(row.total or 0)
        completed = int(row.completed or 0)
        if total <= 0:
            continue
        completion_rate = round((completed / total) * 100, 1)
        fact = f"Completed {completed} of {total} scheduled tasks in the last 14 days"
        adherence_concerns.append(
            {
                "patient_id": row.patient_id,
                "patient_name": patient_name_map.get(row.patient_id, f"Patient #{row.patient_id}"),
                "concern": fact,
                "issue": fact,
                "severity": None,
                "adherence_percent": completion_rate,
                "completed_tasks": completed,
                "scheduled_tasks": total,
            }
        )

    adherence_concerns.sort(key=lambda item: (item["adherence_percent"], item["patient_id"]))

    _t_notif_pid = _cast(Notification.template_params["patient_id"].astext, _SAInteger)
    open_alerts = (
        db.query(Notification)
        .filter(
            _t_notif_pid.in_(patient_ids),
            Notification.is_resolved.is_(False),
            # Imported history stays out; a live escalation does not. Keying on
            # reference_type excluded both, because create_alert() stamps the
            # same value the v979/v980 backfill did.
            ac.not_migration_backfill(),
            # S3: a notice that a draft awaits review is workflow, owned by the
            # approval queue; it is not an alert about the patient and never
            # raises high_risk_count (staging: six escalated drafts read as six
            # high-risk patients).
            ~workflow_notice_clause(),
        )
        .order_by(Notification.created_at.desc())
        .all()
    )

    def _alert_patient_id(row: Notification) -> int:
        try:
            return int((row.template_params or {}).get("patient_id"))
        except (TypeError, ValueError):
            return 0

    high_alert_patients = {
        _alert_patient_id(alert)
        for alert in open_alerts
        if (alert.priority or "").lower() in {"high", "critical"}
    }
    review_patients = {_alert_patient_id(alert) for alert in open_alerts}

    _t_priority_to_severity = {
        "critical": "critical",
        "high": "high",
        "normal": "medium",
    }
    alerts_to_review = [
        {
            "alert_id": alert.id,
            "patient_id": _alert_patient_id(alert),
            "patient_name": patient_name_map.get(
                _alert_patient_id(alert),
                f"Patient #{_alert_patient_id(alert)}",
            ),
            "message": alert.body or alert.title,
            "severity": _t_priority_to_severity.get((alert.priority or "normal").lower(), "medium"),
            "type": alert.notification_type,
            "created_at": alert.created_at.isoformat() if alert.created_at else None,
        }
        for alert in open_alerts[:10]
    ]

    return {
        "date": today.isoformat(),
        "high_risk_count": len(high_alert_patients),
        # No completion rate is classified as non-adherent here (S9); the rates are listed.
        "non_adherent_count": None,
        "needs_review_count": len(review_patients),
        # alerts_to_review is capped at 10 for payload size, so a client that
        # counted it would under-report. The doctor's first screen shows an
        # "open alerts" figure, and it has to be the real one.
        "open_alert_count": len(open_alerts),
        "adherence_concerns": adherence_concerns[:20],
        "adherence_risks": adherence_concerns[:20],  # alias for older clients
        "alerts_to_review": alerts_to_review,
    }
