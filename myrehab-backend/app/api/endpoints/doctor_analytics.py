from app.core.clinic_time import clinic_today
from datetime import timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import case, func
from sqlalchemy.orm import Session

from app.api.deps import get_current_clinic_id, get_user_id_as_int, require_verified_doctor
from app.schemas.responses import GenericEndpointResponse
from app.db.database import get_db
from app.models.daily_log import DailyLog
from app.models.daily_task import DailyTask
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan

from app.api.endpoints.doctor.common import _ACTIVE_PLAN_STATUSES

router = APIRouter()


_AT_RISK_THRESHOLD = 0.6
_OK_THRESHOLD = 0.8



# ---------------------------------------------------------------- absence --
# A day nobody measured is not a day everyone scored zero. These three keep
# that distinction on the wire, in the shape PainTrendResponse already set:
# an optional value carried with the count of observations behind it.
#
# The opposite error matters just as much -- a patient who genuinely reports 0
# pain, or a day where every scheduled task was genuinely missed, is DATA. Only
# the absence of an observation becomes null, which is why these read from the
# presence of a key rather than from the truthiness of a value.

def daily_value_series(days, value_map, *, ndigits=2):
    """One value per day; None where that day carries no observation at all."""
    return [
        round(float(value_map[d]), ndigits) if d in value_map else None
        for d in days
    ]


def daily_ratio_series(days, totals_map):
    """completed/total per day; None where nothing was scheduled to comply with."""
    out = []
    for d in days:
        total, completed = totals_map.get(d, (0, 0))
        out.append(round(completed / total, 4) if total > 0 else None)
    return out


def mean_of_measured(values):
    """Mean over the days that carry a measurement; None when none do.

    Dividing by every day -- the previous behaviour -- drags a real average
    toward zero in proportion to how much data is missing.
    """
    measured = [v for v in values if v is not None]
    if not measured:
        return None
    return round(sum(measured) / len(measured), 4)


def observation_counts(days, count_map):
    """The denominator that travels with the series: observations per day."""
    return [int(count_map.get(d, 0)) for d in days]


@router.get("/summary", response_model=GenericEndpointResponse)
def get_doctor_analytics_summary(
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Compatibility endpoint for doctor frontend analytics screen.
    """
    doctor_id = get_user_id_as_int(current_user)

    assigned_patient_ids = [
        row.patient_id
        for row in db.query(DoctorPatient.patient_id)
        .join(Patient, Patient.id == DoctorPatient.patient_id)
        .filter(
            active_assignment_filter(doctor_id=doctor_id, clinic_id=clinic_id),
            Patient.clinic_id == clinic_id,
            Patient.enrollment_status == "active",
        )
        .all()
    ]

    today = clinic_today()
    days = [today - timedelta(days=offset) for offset in range(6, -1, -1)]
    week_labels = [d.strftime("%a") for d in days]
    # Clinic-local calendar dates (Asia/Tashkent) of each day, ISO; clients localise
    # the axis from these rather than the English weekday abbreviations.
    day_dates = [d.isoformat() for d in days]

    if not assigned_patient_ids:
        return {
            "total_patients": 0,
            "active_patients": 0,
            "at_risk_patients": 0,
            # A doctor with no patients has measured nothing; that is not a
            # week of zero pain and zero adherence.
            "avg_compliance": None,
            "weekly_compliance": [None for _ in days],
            "weekly_pain_avg": [None for _ in days],
            "weekly_task_totals": [0 for _ in days],
            "weekly_pain_counts": [0 for _ in days],
            "diagnosis_distribution": {},
            "week_labels": week_labels,
            "day_dates": day_dates,
            "time_zone": "Asia/Tashkent",
        }

    active_patients = (
        db.query(func.count(func.distinct(RehabPlan.patient_id)))
        .filter(
            RehabPlan.patient_id.in_(assigned_patient_ids),
            RehabPlan.clinic_id == clinic_id,
            func.lower(RehabPlan.status).in_(list(_ACTIVE_PLAN_STATUSES)),
            RehabPlan.is_current_version.is_(True),
        )
        .scalar()
        or 0
    )

    task_rows = (
        db.query(
            DailyTask.scheduled_date.label("scheduled_date"),
            func.count(DailyTask.id).label("total"),
            func.sum(case((DailyTask.status == "completed", 1), else_=0)).label("completed"),
        )
        .filter(
            DailyTask.patient_id.in_(assigned_patient_ids),
            DailyTask.scheduled_date >= days[0],
            DailyTask.scheduled_date <= days[-1],
        )
        .group_by(DailyTask.scheduled_date)
        .all()
    )
    task_map = {
        row.scheduled_date: (int(row.total or 0), int(row.completed or 0)) for row in task_rows
    }

    weekly_compliance = daily_ratio_series(days, task_map)
    weekly_task_totals = observation_counts(days, {d: task_map.get(d, (0, 0))[0] for d in days})
    avg_compliance = mean_of_measured(weekly_compliance)

    patient_task_rows = (
        db.query(
            DailyTask.patient_id.label("patient_id"),
            func.count(DailyTask.id).label("total"),
            func.sum(case((DailyTask.status == "completed", 1), else_=0)).label("completed"),
        )
        .filter(
            DailyTask.patient_id.in_(assigned_patient_ids),
            DailyTask.scheduled_date >= days[0],
            DailyTask.scheduled_date <= days[-1],
        )
        .group_by(DailyTask.patient_id)
        .all()
    )
    at_risk_patients = 0
    for row in patient_task_rows:
        total = int(row.total or 0)
        completed = int(row.completed or 0)
        if total > 0 and (completed / total) < 0.5:
            at_risk_patients += 1

    pain_rows = (
        db.query(
            DailyLog.log_date.label("log_date"),
            func.avg(DailyLog.pain_score).label("avg_pain"),
            # The denominator travels with the average, as sessions_analyzed
            # does in PainTrendResponse. Without it a client cannot tell one
            # patient's score from a ward's.
            func.count(DailyLog.id).label("n"),
        )
        .filter(
            DailyLog.patient_id.in_(assigned_patient_ids),
            DailyLog.log_date >= days[0],
            DailyLog.log_date <= days[-1],
            DailyLog.pain_score.isnot(None),
        )
        .group_by(DailyLog.log_date)
        .all()
    )
    # `or 0.0` erased a genuine average of 0 as well as a missing row; the
    # presence of the key is what says an observation exists.
    pain_map = {row.log_date: float(row.avg_pain) for row in pain_rows if row.avg_pain is not None}
    pain_counts = {row.log_date: int(row.n or 0) for row in pain_rows}
    weekly_pain_avg = daily_value_series(days, pain_map, ndigits=2)
    weekly_pain_counts = observation_counts(days, pain_counts)

    diagnosis_rows = (
        db.query(
            RehabPlan.diagnosis_hash.label("diagnosis_hash"),
            func.min(RehabPlan.id).label("representative_id"),
            func.count(RehabPlan.id).label("count"),
        )
        .filter(
            RehabPlan.patient_id.in_(assigned_patient_ids),
            RehabPlan.clinic_id == clinic_id,
            RehabPlan.is_current_version.is_(True),
        )
        .group_by(RehabPlan.diagnosis_hash)
        .order_by(func.count(RehabPlan.id).desc())
        .limit(8)
        .all()
    )
    representative_ids = [row.representative_id for row in diagnosis_rows]
    label_rows = (
        db.query(RehabPlan.id, RehabPlan.diagnosis)
        .filter(RehabPlan.id.in_(representative_ids))
        .all()
        if representative_ids
        else []
    )
    labels = dict(label_rows)
    diagnosis_distribution = {
        labels.get(row.representative_id, "Unknown"): float(row.count or 0)
        for row in diagnosis_rows
    }

    return {
        "total_patients": int(len(assigned_patient_ids)),
        "active_patients": int(active_patients),
        "at_risk_patients": int(at_risk_patients),
        "avg_compliance": avg_compliance,
        "weekly_compliance": weekly_compliance,
        "weekly_pain_avg": weekly_pain_avg,
        "weekly_task_totals": weekly_task_totals,
        "weekly_pain_counts": weekly_pain_counts,
        "diagnosis_distribution": diagnosis_distribution,
        "week_labels": week_labels,
        "day_dates": day_dates,
        "time_zone": "Asia/Tashkent",
    }


def _bucket(pct: float) -> str:
    if pct >= _OK_THRESHOLD:
        return "ok"
    if pct >= _AT_RISK_THRESHOLD:
        return "watch"
    return "at_risk"


@router.get("/compliance", response_model=GenericEndpointResponse)
def get_doctor_compliance_overview(
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Doctor compliance dashboard: weekly trend + per-patient adherence."""
    doctor_id = get_user_id_as_int(current_user)
    today = clinic_today()
    week_start = today - timedelta(days=6)
    days = [week_start + timedelta(days=offset) for offset in range(7)]
    week_labels = [d.strftime("%a") for d in days]
    # Clinic-local calendar dates (Asia/Tashkent) of each day, ISO; clients localise
    # the axis from these rather than the English weekday abbreviations.
    day_dates = [d.isoformat() for d in days]

    assigned_rows = (
        db.query(Patient)
        .join(DoctorPatient, DoctorPatient.patient_id == Patient.id)
        .filter(
            active_assignment_filter(doctor_id=doctor_id, clinic_id=clinic_id),
            Patient.clinic_id == clinic_id,
            Patient.enrollment_status == "active",
        )
        .all()
    )

    if not assigned_rows:
        return {
            "summary": {
                # No assigned patients means nothing was measured, which is
                # not a week of zero adherence.
                "avg_compliance": None,
                "weekly_compliance": [None] * 7,
                "weekly_task_totals": [0] * 7,
                "week_labels": week_labels,
                "day_dates": day_dates,
                "time_zone": "Asia/Tashkent",
                "at_risk_count": 0,
                "watch_count": 0,
                "ok_count": 0,
                "missed_today_total": 0,
                "total_patients": 0,
            },
            "patients": [],
        }

    patient_ids = [p.id for p in assigned_rows]

    active_plan_patient_ids = {
        row.patient_id
        for row in db.query(RehabPlan.patient_id)
        .filter(
            RehabPlan.patient_id.in_(patient_ids),
            RehabPlan.clinic_id == clinic_id,
            func.lower(RehabPlan.status).in_(list(_ACTIVE_PLAN_STATUSES)),
            RehabPlan.is_current_version.is_(True),
        )
        .distinct()
        .all()
    }

    week_rows = (
        db.query(
            DailyTask.scheduled_date.label("scheduled_date"),
            func.count(DailyTask.id).label("total"),
            func.sum(case((DailyTask.status == "completed", 1), else_=0)).label("completed"),
        )
        .filter(
            DailyTask.patient_id.in_(patient_ids),
            DailyTask.scheduled_date >= week_start,
            DailyTask.scheduled_date <= today,
        )
        .group_by(DailyTask.scheduled_date)
        .all()
    )
    week_map = {
        row.scheduled_date: (int(row.total or 0), int(row.completed or 0)) for row in week_rows
    }
    weekly_compliance = daily_ratio_series(days, week_map)
    weekly_task_totals = observation_counts(days, {d: week_map.get(d, (0, 0))[0] for d in days})
    avg_compliance = mean_of_measured(weekly_compliance)

    per_patient_week = (
        db.query(
            DailyTask.patient_id.label("patient_id"),
            func.count(DailyTask.id).label("total"),
            func.sum(case((DailyTask.status == "completed", 1), else_=0)).label("completed"),
        )
        .filter(
            DailyTask.patient_id.in_(patient_ids),
            DailyTask.scheduled_date >= week_start,
            DailyTask.scheduled_date <= today,
        )
        .group_by(DailyTask.patient_id)
        .all()
    )
    week_per_patient = {
        row.patient_id: (int(row.total or 0), int(row.completed or 0)) for row in per_patient_week
    }

    per_patient_today = (
        db.query(
            DailyTask.patient_id.label("patient_id"),
            func.count(DailyTask.id).label("total"),
            func.sum(case((DailyTask.status == "completed", 1), else_=0)).label("completed"),
        )
        .filter(
            DailyTask.patient_id.in_(patient_ids),
            DailyTask.scheduled_date == today,
        )
        .group_by(DailyTask.patient_id)
        .all()
    )
    today_per_patient = {
        row.patient_id: (int(row.total or 0), int(row.completed or 0)) for row in per_patient_today
    }

    patients_payload = []
    bucket_counts = {"ok": 0, "watch": 0, "at_risk": 0}
    missed_today_total = 0

    for p in assigned_rows:
        wk_total, wk_completed = week_per_patient.get(p.id, (0, 0))
        td_total, td_completed = today_per_patient.get(p.id, (0, 0))
        adherence_pct = (wk_completed / wk_total) if wk_total > 0 else 0.0
        missed_today = max(0, td_total - td_completed)
        missed_today_total += missed_today

        bucket = _bucket(adherence_pct) if wk_total > 0 else "watch"
        bucket_counts[bucket] += 1

        patients_payload.append(
            {
                "patient_id": p.id,
                "name": p.display_name or f"Patient #{p.id}",
                "diagnosis": p.diagnosis or None,
                "adherence_pct": round(adherence_pct, 4),
                "tasks_total_week": wk_total,
                "tasks_completed_week": wk_completed,
                "tasks_total_today": td_total,
                "tasks_completed_today": td_completed,
                "missed_today": missed_today,
                "active_plan": p.id in active_plan_patient_ids,
                "bucket": bucket,
            }
        )

    patients_payload.sort(key=lambda r: (r["adherence_pct"], -r["missed_today"]))

    return {
        "summary": {
            "avg_compliance": avg_compliance,
            "weekly_compliance": weekly_compliance,
            "weekly_task_totals": weekly_task_totals,
            "week_labels": week_labels,
            "day_dates": day_dates,
            "time_zone": "Asia/Tashkent",
            "at_risk_count": bucket_counts["at_risk"],
            "watch_count": bucket_counts["watch"],
            "ok_count": bucket_counts["ok"],
            "missed_today_total": missed_today_total,
            "total_patients": len(assigned_rows),
        },
        "patients": patients_payload,
    }
