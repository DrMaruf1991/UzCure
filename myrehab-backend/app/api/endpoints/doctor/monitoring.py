"""`GET /doctor/monitoring` — the whole caseload on one screen, ranked server-side.

The mobile Monitoring screen made three calls and then one per patient, saw
only the first 20 patients, and decided critical/high/safe itself from
"progress < 70". This answers all of it in one call and a fixed number of
queries, however many patients the doctor has.

Severity is the workload queue's rank and nothing else
(`doctor_workload.queue_rank`): the explicit alerts and unreviewed task safety
flags that approved rules already raised. No threshold is invented here —
there is no progress cut-off, and a patient with no alert is `low`, never
"safe". Whether the chosen measure exists at all is `data_state`, a
separate fact.
"""

from datetime import datetime, timedelta, timezone
from typing import Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import case, func
from sqlalchemy.orm import Session

from app.api.deps import get_user_id_as_int, require_verified_doctor
from app.api.deps.tenant import get_current_clinic_id
from app.api.endpoints.doctor_workload import (
    descriptive_measures,
    explicit_alerts,
    queue_rank,
    unreviewed_task_flags,
)
from app.core.clinic_time import clinic_today
from app.db.database import get_db
from app.models.daily_log import DailyLog
from app.models.daily_task import DailyTask
from app.models.patient import Patient
from app.models.patient_vital_sign import PatientVitalSign
from app.models.rehab_plan import RehabPlan
from app.schemas.responses import DoctorPatientsRegistryPaginationResponse
from app.services.doctor_patient_service import get_assigned_patient_name_map

router = APIRouter()

_SERIES_POINTS = 14
_SEVERITIES = ("critical", "high", "moderate", "low")
# The vital a row shows: the first of these the patient's latest reading
# carries. Labels are the canonical reading keys.
_VITALS = (
    ("bp_systolic", "systolic_bp", "mmHg"),
    ("heart_rate", "heart_rate", "bpm"),
    ("spo2", "spo2", "%"),
    ("temperature", "temperature", "°C"),
    ("blood_glucose", "blood_glucose", "mmol/L"),
    ("respiratory_rate", "respiratory_rate", "/min"),
    ("weight", "weight_kg", "kg"),
)


class MonitoringRow(BaseModel):
    patient_id: int
    patient_name: str
    diagnosis: Optional[str] = None
    phase_number: Optional[int] = None
    total_phases: Optional[int] = None
    severity: str  # critical | high | moderate | low
    severity_reason_code: str  # task_safety_flags | unresolved_alerts | none
    value: Optional[float] = None
    value_label: Optional[str] = None  # adherence | pain | bp_systolic | heart_rate | ...
    value_unit: Optional[str] = None
    series: List[float] = []  # oldest first, at most 14 points
    trend_delta: Optional[float] = None  # last series point minus the first, in value_unit
    data_state: str  # observed | no_data_yet


class MonitoringCounts(BaseModel):
    critical: int = 0
    high: int = 0
    moderate: int = 0
    low: int = 0
    no_data: int = 0


class DoctorMonitoringResponse(BaseModel):
    metric: str
    generated_at: str
    counts: MonitoringCounts
    patients: List[MonitoringRow]
    pagination: DoctorPatientsRegistryPaginationResponse


def _daily_adherence(db: Session, ids: List[int], start) -> Dict[int, List[float]]:
    rows = (
        db.query(
            DailyTask.patient_id,
            DailyTask.scheduled_date,
            func.count(DailyTask.id),
            func.sum(case((DailyTask.status == "completed", 1), else_=0)),
        )
        .filter(
            DailyTask.patient_id.in_(ids),
            DailyTask.scheduled_date >= start,
            DailyTask.scheduled_date <= start + timedelta(days=_SERIES_POINTS - 1),
        )
        .group_by(DailyTask.patient_id, DailyTask.scheduled_date)
        .order_by(DailyTask.patient_id, DailyTask.scheduled_date)
        .all()
    )
    series: Dict[int, List[float]] = {}
    for patient_id, _day, total, done in rows:
        series.setdefault(patient_id, []).append(round(int(done or 0) / total * 100, 1))
    return series


def _daily_pain(db: Session, ids: List[int], start) -> Dict[int, List[float]]:
    rows = (
        db.query(DailyLog.patient_id, DailyLog.log_date, func.avg(DailyLog.pain_score))
        .filter(
            DailyLog.patient_id.in_(ids),
            DailyLog.log_date >= start,
            DailyLog.pain_score.isnot(None),
        )
        .group_by(DailyLog.patient_id, DailyLog.log_date)
        .order_by(DailyLog.patient_id, DailyLog.log_date)
        .all()
    )
    series: Dict[int, List[float]] = {}
    for patient_id, _day, avg in rows:
        series.setdefault(patient_id, []).append(round(float(avg), 1))
    return series


def _recent_vitals(db: Session, ids: List[int]) -> Dict[int, list]:
    """Each patient's last `_SERIES_POINTS` readings, oldest first, in one query."""
    rank = (
        func.row_number()
        .over(
            partition_by=PatientVitalSign.patient_id,
            order_by=(PatientVitalSign.recorded_at.desc(), PatientVitalSign.id.desc()),
        )
        .label("rank")
    )
    columns = [getattr(PatientVitalSign, column) for _, column, _ in _VITALS]
    latest = (
        db.query(PatientVitalSign.patient_id, PatientVitalSign.recorded_at, *columns, rank)
        .filter(PatientVitalSign.patient_id.in_(ids))
        .subquery()
    )
    rows = (
        db.query(latest)
        .filter(latest.c.rank <= _SERIES_POINTS)
        .order_by(latest.c.patient_id, latest.c.recorded_at)
        .all()
    )
    readings: Dict[int, list] = {}
    for row in rows:
        readings.setdefault(row.patient_id, []).append(row)
    return readings


def _vital_measure(readings: list) -> tuple:
    """(label, unit, value, series) of the first vital the latest reading carries."""
    if readings:
        latest = readings[-1]
        for label, column, unit in _VITALS:
            if getattr(latest, column) is not None:
                series = [float(getattr(r, column)) for r in readings if getattr(r, column) is not None]
                return label, unit, series[-1], series
    return None, None, None, []


def _attach_plan_context(db: Session, rows: List[dict], clinic_id: int) -> None:
    """Diagnosis and phase for one page — they decrypt, so not for the whole caseload.

    The latest current plan per patient, the registry's own rule.
    """
    ids = [row["patient_id"] for row in rows]
    if not ids:
        return
    plans: Dict[int, RehabPlan] = {}
    for plan in (
        db.query(RehabPlan)
        .filter(
            RehabPlan.patient_id.in_(ids),
            RehabPlan.clinic_id == clinic_id,
            RehabPlan.is_current_version.is_(True),
        )
        .order_by(RehabPlan.created_at.desc())
    ):
        plans.setdefault(plan.patient_id, plan)
    diagnoses = dict(db.query(Patient.id, Patient.diagnosis).filter(Patient.id.in_(ids)).all())
    for row in rows:
        plan = plans.get(row["patient_id"])
        row["diagnosis"] = (plan.diagnosis if plan and plan.diagnosis else None) or diagnoses.get(
            row["patient_id"]
        )
        row["phase_number"] = plan.current_phase_number if plan else None
        row["total_phases"] = plan.total_phases if plan else None


@router.get("/monitoring", response_model=DoctorMonitoringResponse)
def get_doctor_monitoring(
    metric: Literal["adherence", "pain", "vitals"] = Query(default="adherence"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Every assigned patient, most urgent first, with one measure each.

    `value` for adherence and pain is the workload queue's own 7-day figure
    (`descriptive_measures`); for vitals it is the latest reading of the
    first measure in `_VITALS` that reading carries.
    """
    doctor_user_id = get_user_id_as_int(current_user)
    # ponytail: ranks the whole caseload in memory before paging; push the sort
    # into SQL if a doctor's caseload reaches thousands.
    names = get_assigned_patient_name_map(db, doctor_id=doctor_user_id, clinic_id=clinic_id)
    ids = sorted(names)
    today = clinic_today()

    if not ids:
        measure: Dict[int, tuple] = {}
    elif metric == "vitals":
        readings = _recent_vitals(db, ids)
        measure = {pid: _vital_measure(readings.get(pid, [])) for pid in ids}
    else:
        measures = descriptive_measures(db, ids, today)
        if metric == "adherence":
            # The series ends yesterday: today's tasks are still pending until
            # the patient does them, so a today point would show every
            # patient's adherence falling, every morning.
            start = today - timedelta(days=_SERIES_POINTS)
            label, unit, index, daily = "adherence", "%", 1, _daily_adherence(db, ids, start)
        else:
            # A pain score logged today is already a complete measurement.
            start = today - timedelta(days=_SERIES_POINTS - 1)
            label, unit, index, daily = "pain", "/10", 0, _daily_pain(db, ids, start)
        measure = {}
        for pid in ids:
            raw = measures[pid][index]
            measure[pid] = (label, unit, round(raw, 1) if raw is not None else None, daily.get(pid, []))

    alerts = explicit_alerts(db, ids)
    flags = unreviewed_task_flags(db, ids)
    ranked = []
    for pid in ids:
        alert_count, highest = alerts.get(pid, (0, None))
        task_flags = flags.get(pid, 0)
        score, severity = queue_rank(alert_count, highest, task_flags)
        label, unit, value, series = measure[pid]
        ranked.append(
            (
                score,
                {
                    "patient_id": pid,
                    "patient_name": names[pid],
                    "severity": severity,
                    "severity_reason_code": "task_safety_flags"
                    if task_flags
                    else "unresolved_alerts"
                    if alert_count
                    else "none",
                    "value": value,
                    "value_label": label,
                    "value_unit": unit,
                    "series": series,
                    "trend_delta": round(series[-1] - series[0], 1) if len(series) >= 2 else None,
                    "data_state": "observed" if value is not None else "no_data_yet",
                },
            )
        )
    ranked.sort(key=lambda item: (-item[0], item[1]["patient_name"].lower(), item[1]["patient_id"]))

    counts = {severity: 0 for severity in _SEVERITIES}
    for _, row in ranked:
        counts[row["severity"]] += 1
    counts["no_data"] = sum(1 for _, row in ranked if row["data_state"] == "no_data_yet")

    offset = (page - 1) * page_size
    page_rows = [row for _, row in ranked[offset : offset + page_size]]
    _attach_plan_context(db, page_rows, clinic_id)

    return {
        "metric": metric,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "counts": counts,
        "patients": page_rows,
        "pagination": {"page": page, "page_size": page_size, "total": len(ranked)},
    }
