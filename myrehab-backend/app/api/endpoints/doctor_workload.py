"""Doctor workload queue ordered only by existing explicit alert priority.

Measurements are returned as descriptive context. This endpoint does not
derive clinical thresholds, risk scores, red flags, or evidence claims.
"""

import logging
from app.core.clinic_time import clinic_today
from datetime import date, datetime, timedelta, timezone
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session
from sqlalchemy import case, func

from app.db.database import get_db
from app.api.deps import require_verified_doctor, get_user_id_as_int, get_current_clinic_id
from app.core.messages import get_message, MessageKey
from app.models.user import User
from app.models.patient import Patient
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.notification import Notification
from sqlalchemy import cast as _cast, Integer as _SAInteger
from app.models.daily_log import DailyLog
from app.models.daily_task import DailyTask
from app.models.rehab_plan import RehabPlan
from app.models.patient_lab_result import PatientLabResult
from app.services import alert_compat as ac
from app.services.doctor_today import workflow_notice_clause

logger = logging.getLogger(__name__)
router = APIRouter()


# ─── Schemas ──────────────────────────────────────────────────────────


class TaskSafetyFlagSummary(BaseModel):
    task_id: int
    scheduled_date: date
    exercise_name: str
    reason: Optional[str] = None
    patient_acknowledged: bool


# --------------------------------------------------------------- condition --
# Every row states whether it rests on an observation. The client used to infer
# this from the values, and the inference went wrong in the dangerous
# direction: `adherence_rate_7d == 0.0` means tasks WERE prescribed and none
# completed -- the most non-adherent patient on the ward -- and a
# `rate > 0` test classified exactly that patient as unmeasured, printing
# "insufficient data" over a real measurement.
#
# The server knows which zeros are real, because it knows the denominator. So
# the server says, and the client stops guessing. The vocabulary is closed and
# exported so a reader can be exhaustive over it.
DATA_STATES = ("observed", "no_data_yet")


def row_data_state(*, avg_pain_7d, adherence_rate_7d) -> str:
    """Did anything get measured for this patient in the window?

    Reads presence, never truthiness: 0.0 pain and 0.0 adherence are both
    measurements. `None` is the only absence, and it is the only thing these
    two fields use to mean "nothing was scheduled / nothing was logged".
    """
    observed = avg_pain_7d is not None or adherence_rate_7d is not None
    return "observed" if observed else "no_data_yet"


class PatientRiskScore(BaseModel):
    patient_id: int
    patient_name: str
    risk_score: float  # compatibility field: explicit-alert queue rank 1-4
    risk_level: str  # critical, high, moderate, low
    unresolved_alerts: int
    unreviewed_task_safety_flags: int = 0
    task_safety_flags: List[TaskSafetyFlagSummary] = Field(default_factory=list)
    avg_pain_7d: Optional[float] = None
    adherence_rate_7d: Optional[float] = None
    # The row's own statement about its condition. See row_data_state().
    data_state: str = "no_data_yet"
    abnormal_labs: int
    days_since_activity: Optional[int] = None
    active_plan: bool
    top_concern: str  # compatibility copy; clients should localize the code
    top_concern_code: str  # none, unresolved_alerts, missing_plan
    top_concern_count: int = 0
    model_config = ConfigDict(from_attributes=True)


# An unscored patient outranks every scored one. The scored ranks are 1-4, so this
# sits above them deliberately: a patient nobody could assess is the first one a
# doctor should look at, not the last.
UNSCORED_RANK = 5.0
UNSCORED_LEVEL = "unknown"


class WorkloadSummary(BaseModel):
    total_patients: int
    # total_patients counts everyone assigned, so it will exceed the four level
    # counts whenever this is non-zero. That gap is the point: it is what makes a
    # scoring failure visible instead of silently shortening the queue.
    unscored_count: int = 0
    critical_count: int
    high_count: int
    moderate_count: int
    low_count: int
    patients: List[PatientRiskScore]


class TaskSafetyReviewResult(BaseModel):
    task_id: int
    patient_id: int
    reviewed_at: datetime
    reviewed_by: int
    disposition: str


class TaskSafetyReviewRequest(BaseModel):
    disposition: Literal["continue_current_plan"]


def _queue_priority(alert_count: int, highest_priority: str | None) -> tuple[float, str]:
    """Return a workflow rank derived only from an explicit alert priority.

    This is deliberately not a clinical risk model. Clinical escalation must
    already have been created from patient-specific approved rules before this
    queue sees it; pain, adherence, or inactivity values are never converted
    into new thresholds here.
    """
    if highest_priority == "critical":
        return 4.0, "critical"
    if highest_priority == "high":
        return 3.0, "high"
    if alert_count > 0:
        return 2.0, "moderate"
    return 1.0, "low"


# ─── Shared measures ──────────────────────────────────────────────────
#
# One definition, two shapes: `_compute_risk_score` asks about one patient,
# `/doctor/monitoring` about a whole caseload in a few GROUP BYs. Both read
# these, so a monitoring row can never rank a patient differently from the
# workload queue and the Patient 360 risk card.


def _alert_patient_id():
    # Legacy Alert rows were backfilled with patient_id only in JSONB.
    return _cast(Notification.template_params["patient_id"].astext, _SAInteger)


_UNREVIEWED_TASK_FLAG = (
    DailyTask.red_flag_triggered.is_(True),
    DailyTask.clinician_reviewed_at.is_(None),
)


def explicit_alerts(db: Session, patient_ids: List[int]) -> dict[int, tuple[int, Optional[str]]]:
    """{patient_id: (unresolved alert count, "critical" | "high" | None)}; absent = none."""
    if not patient_ids:
        return {}
    pid = _alert_patient_id()
    rows = (
        db.query(
            pid,
            func.count(Notification.id),
            func.sum(case((Notification.priority == "critical", 1), else_=0)),
            func.sum(case((Notification.priority == "high", 1), else_=0)),
        )
        .filter(
            pid.in_(patient_ids),
            Notification.is_resolved == False,
            ac.not_migration_backfill(),
            # S3: a notice that a draft awaits review is workflow, not a
            # clinical alert about the patient; it never raises their risk.
            ~workflow_notice_clause(),
        )
        .group_by(pid)
        .all()
    )
    return {
        int(patient_id): (int(count), "critical" if critical else "high" if high else None)
        for patient_id, count, critical, high in rows
    }


def unreviewed_task_flags(db: Session, patient_ids: List[int]) -> dict[int, int]:
    """{patient_id: task safety flags no clinician has reviewed}; absent = none."""
    if not patient_ids:
        return {}
    rows = (
        db.query(DailyTask.patient_id, func.count(DailyTask.id))
        .filter(DailyTask.patient_id.in_(patient_ids), *_UNREVIEWED_TASK_FLAG)
        .group_by(DailyTask.patient_id)
        .all()
    )
    return {patient_id: int(count) for patient_id, count in rows}


def queue_rank(
    alert_count: int, highest_priority: Optional[str], task_flags: int
) -> tuple[float, str]:
    """The workload rank once task safety flags join the alerts: each flag
    counts as an alert, and any flag makes the patient at least `high`."""
    if task_flags:
        alert_count += task_flags
        highest_priority = highest_priority or "high"
    return _queue_priority(alert_count, highest_priority)


def descriptive_measures(
    db: Session, patient_ids: List[int], today: date
) -> dict[int, tuple[Optional[float], Optional[float]]]:
    """{patient_id: (avg_pain_7d, adherence_rate_7d)}, unrounded, for every id.

    `None` means nothing was logged or scheduled — never 0 (see row_data_state).
    Adherence counts the 7 days ending yesterday: the scheduler writes a week
    of tasks ahead, and today's stay pending until the patient does them.
    """
    if not patient_ids:
        return {}
    since = today - timedelta(days=7)
    pain = dict(
        db.query(DailyLog.patient_id, func.avg(DailyLog.pain_score))
        .filter(
            DailyLog.patient_id.in_(patient_ids),
            DailyLog.log_date >= since,
            DailyLog.pain_score.isnot(None),
        )
        .group_by(DailyLog.patient_id)
        .all()
    )
    tasks = {
        patient_id: (int(total), int(done or 0))
        for patient_id, total, done in db.query(
            DailyTask.patient_id,
            func.count(DailyTask.id),
            func.sum(case((DailyTask.status == "completed", 1), else_=0)),
        )
        .filter(
            DailyTask.patient_id.in_(patient_ids),
            DailyTask.scheduled_date >= since,
            DailyTask.scheduled_date < today,
        )
        .group_by(DailyTask.patient_id)
        .all()
    }
    measures = {}
    for patient_id in patient_ids:
        avg = pain.get(patient_id)
        total, done = tasks.get(patient_id, (0, 0))
        measures[patient_id] = (
            float(avg) if avg is not None else None,
            done / total * 100 if total else None,
        )
    return measures


# ─── Risk computation ─────────────────────────────────────────────────


def _compute_risk_score(
    db: Session,
    patient_id: int,
    patient_name: str,
) -> PatientRiskScore:
    """Project explicit alerts and descriptive patient-record measurements."""
    now = datetime.now(timezone.utc)
    today = clinic_today()

    top_concern = "No explicit alert"
    top_concern_code = "none"
    top_concern_count = 0

    # 1. Unresolved notifications (legacy Alert rows backfilled here; new
    # rows write directly to notifications). patient_id lives in JSONB.
    alert_count, highest_priority = explicit_alerts(db, [patient_id]).get(patient_id, (0, None))
    if alert_count > 0:
        top_concern = f"{alert_count} unresolved alert(s)"
        top_concern_code = "unresolved_alerts"
        top_concern_count = alert_count

    # A task safety flag is already an explicit clinical event produced by the
    # approved exercise's patient-specific stop threshold. Derive this work
    # directly from the patient record so notification/push failure cannot hide
    # it from the assigned clinician queue.
    flagged_tasks = (
        db.query(DailyTask)
        .filter(DailyTask.patient_id == patient_id, *_UNREVIEWED_TASK_FLAG)
        .order_by(DailyTask.completed_at.desc(), DailyTask.id.desc())
        .all()
    )
    task_safety_flags = len(flagged_tasks)
    if task_safety_flags:
        top_concern = f"{task_safety_flags} unreviewed task safety flag(s)"
        top_concern_code = "task_safety_flags"
        top_concern_count = task_safety_flags

    # 2-3. Descriptive pain and adherence. Neither creates a clinical priority
    # here, and no application-owned cut-off is applied.
    avg_pain, adherence_rate = descriptive_measures(db, [patient_id], today)[patient_id]
    # 4. Provider-flagged lab state, displayed but not rescored here.
    abnormal_lab_count = (
        db.query(func.count(PatientLabResult.id))
        .filter(
            PatientLabResult.patient_id == patient_id,
            PatientLabResult.is_current == True,
            PatientLabResult.is_abnormal == True,
        )
        .scalar()
        or 0
    )

    # 5. Descriptive days since activity. A missed-event alert must originate
    # from the patient's prescribed schedule, not an application constant.
    last_task = (
        db.query(DailyTask)
        .filter(
            DailyTask.patient_id == patient_id,
            DailyTask.status == "completed",
        )
        .order_by(
            DailyTask.completed_at.desc()
            if hasattr(DailyTask, "completed_at")
            else DailyTask.scheduled_date.desc()
        )
        .first()
    )

    days_since = None
    if last_task:
        last_date = getattr(last_task, "completed_at", None) or datetime.combine(
            last_task.scheduled_date, datetime.min.time()
        ).replace(tzinfo=timezone.utc)
        if isinstance(last_date, datetime):
            days_since = (now - last_date).days
        elif isinstance(last_date, date):
            days_since = (today - last_date).days
    # Active plan check
    has_plan = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.patient_id == patient_id,
            RehabPlan.status.in_(["active", "approved"]),
        )
        .first()
        is not None
    )

    if not has_plan and top_concern == "No explicit alert":
        top_concern = "No active rehabilitation plan"
        top_concern_code = "missing_plan"

    # Queue order is an ordinal projection of an already-authorized alert, not
    # a newly invented clinical score.
    score, risk_level = queue_rank(alert_count, highest_priority, task_safety_flags)

    return PatientRiskScore(
        patient_id=patient_id,
        patient_name=patient_name,
        risk_score=score,
        risk_level=risk_level,
        unresolved_alerts=alert_count + task_safety_flags,
        unreviewed_task_safety_flags=task_safety_flags,
        task_safety_flags=[
            TaskSafetyFlagSummary(
                task_id=task.id,
                scheduled_date=task.scheduled_date,
                exercise_name=task.exercise_name,
                reason=task.red_flag_reason,
                patient_acknowledged=bool(task.red_flag_acknowledged),
            )
            for task in flagged_tasks
        ],
        avg_pain_7d=round(avg_pain, 1) if avg_pain is not None else None,
        adherence_rate_7d=round(adherence_rate, 1) if adherence_rate is not None else None,
        data_state=row_data_state(avg_pain_7d=avg_pain, adherence_rate_7d=adherence_rate),
        abnormal_labs=abnormal_lab_count,
        days_since_activity=days_since,
        active_plan=has_plan,
        top_concern=top_concern,
        top_concern_code=top_concern_code,
        top_concern_count=top_concern_count,
    )


# ─── Endpoints ────────────────────────────────────────────────────────


@router.get("/", response_model=WorkloadSummary)
def get_workload_prioritization(
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Get all assigned patients sorted by risk score (highest first).
    This is the doctor's AI triage dashboard.
    """
    doctor_id = get_user_id_as_int(current_user)

    # Get all assigned patients
    links = (
        db.query(DoctorPatient, Patient)
        .join(Patient, Patient.id == DoctorPatient.patient_id)
        .filter(
            active_assignment_filter(doctor_id=doctor_id, clinic_id=clinic_id),
        )
        .all()
    )

    patients = []
    unscored = 0
    for link, patient in links:
        pname = f"Patient #{patient.id}"
        try:
            pname = (
                f"{patient.first_name or ''} {patient.last_name or ''}".strip()
                if hasattr(patient, "first_name")
                else (patient.display_name or f"Patient #{patient.id}")
            )
            risk = _compute_risk_score(db, patient.id, pname)
            patients.append(risk)
        except Exception as e:
            # This used to `continue`, and the patient left the doctor's triage queue
            # with nothing in the response to say so -- total_patients was len() of
            # the survivors, so the count could not reveal the loss either. A patient
            # assigned to a doctor is never silently removed from their queue: the
            # scorer failing is a fact about the scorer, not about the patient.
            logger.error(f"[Workload] Risk score failed for patient {patient.id}: {e}")
            unscored += 1
            patients.append(
                PatientRiskScore(
                    patient_id=patient.id,
                    patient_name=pname,
                    risk_score=UNSCORED_RANK,
                    risk_level=UNSCORED_LEVEL,
                    unresolved_alerts=0,
                    abnormal_labs=0,
                    active_plan=False,
                    top_concern="Risk could not be calculated",
                    top_concern_code="scoring_failed",
                )
            )

    # Sort by risk score descending (highest risk first); unscored patients lead.
    patients.sort(key=lambda p: p.risk_score, reverse=True)

    return WorkloadSummary(
        total_patients=len(patients),
        unscored_count=unscored,
        critical_count=sum(1 for p in patients if p.risk_level == "critical"),
        high_count=sum(1 for p in patients if p.risk_level == "high"),
        moderate_count=sum(1 for p in patients if p.risk_level == "moderate"),
        low_count=sum(1 for p in patients if p.risk_level == "low"),
        patients=patients,
    )


@router.post(
    "/task-safety-flags/{task_id}/review",
    response_model=TaskSafetyReviewResult,
)
def review_task_safety_flag(
    task_id: int,
    request: TaskSafetyReviewRequest,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Resolve one threshold-derived task flag after clinician review.

    Patient acknowledgement is intentionally separate: only an assigned,
    verified clinician in the task's clinic can remove this item from the
    clinical work queue.
    """
    doctor_id = get_user_id_as_int(current_user)
    task = (
        db.query(DailyTask)
        .join(
            DoctorPatient,
            (DoctorPatient.patient_id == DailyTask.patient_id)
            & (DoctorPatient.clinic_id == DailyTask.clinic_id),
        )
        .filter(
            DailyTask.id == task_id,
            DailyTask.clinic_id == clinic_id,
            DailyTask.red_flag_triggered.is_(True),
            active_assignment_filter(doctor_id=doctor_id, clinic_id=clinic_id),
        )
        .first()
    )
    if not task:
        raise HTTPException(status_code=404, detail="Task safety flag not found")

    if task.clinician_reviewed_at is None:
        task.clinician_reviewed_at = datetime.now(timezone.utc)
        task.clinician_reviewed_by = doctor_id
        task.clinician_review_disposition = request.disposition
        db.commit()
        db.refresh(task)

    return TaskSafetyReviewResult(
        task_id=task.id,
        patient_id=task.patient_id,
        reviewed_at=task.clinician_reviewed_at,
        reviewed_by=task.clinician_reviewed_by,
        disposition=task.clinician_review_disposition,
    )


@router.get("/patient/{patient_id}", response_model=PatientRiskScore)
def get_patient_risk(
    patient_id: int,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get risk score for a specific patient."""
    doctor_id = get_user_id_as_int(current_user)

    link = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(
                doctor_id=doctor_id, patient_id=patient_id, clinic_id=clinic_id
            ),
        )
        .first()
    )
    if not link:
        raise HTTPException(
            status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND_OR_NOT_ASSIGNED)
        )

    patient = db.query(Patient).filter(Patient.id == patient_id).first()
    pname = (
        f"{patient.first_name or ''} {patient.last_name or ''}".strip()
        if patient and hasattr(patient, "first_name")
        else f"Patient #{patient_id}"
    )

    return _compute_risk_score(db, patient_id, pname)
