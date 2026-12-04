"""The integrated longitudinal timeline and the chartable series of one patient.

Directive 2026-10-18 §5 and module 22: admissions, diagnoses, investigations, medication
changes, rehabilitation, alerts, MDT decisions, visits and the clinician's own statements, in
one time order, each event pointing back to its record. Series are the recorded measurements
only (vitals by parameter with units, completed vs prescribed sessions per day, outcome tools
with their own maxima and units, patient-reported pain): nothing is interpolated, smoothed,
scored or compared against an invented range. Before 2026-10-18 no per-patient timeline or
series existed (``/api/doctor/activity-feed`` has no patient filter; Astra P360-03).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import DateTime, cast, func
from sqlalchemy.orm import Session

from app.models.daily_log import DailyLog
from app.models.daily_task import DailyTask
from app.models.mdt import MdtMeeting, MdtTeam
from app.models.notification import Notification
from app.models.nurse_visit import NurseVisit
from app.models.outcome_tracking import OutcomeAssessment
from app.models.patient_clinical_entry import PatientClinicalEntry
from app.models.patient_lab_result import PatientLabResult
from app.models.patient_medication import PatientMedication
from app.models.patient_vital_sign import PatientVitalSign
from app.models.plan_generation_job import PlanGenerationJob
from app.models.rehab_plan import RehabPlan
from app.models.teleconsultation import TeleconsultSession
from app.services import alert_compat as ac

# Per-source read bound for one page; the merged page is cut to ``limit`` afterwards.
_PER_SOURCE = 200

# Units are properties of the stored columns (models/patient_vital_sign.py), not clinical policy.
VITAL_PARAMETERS: tuple[tuple[str, str], ...] = (
    ("systolic_bp", "mmHg"), ("diastolic_bp", "mmHg"), ("heart_rate", "bpm"),
    ("respiratory_rate", "breaths/min"), ("temperature", "°C"), ("spo2", "%"),
    ("blood_glucose", "mg/dL"), ("weight_kg", "kg"),
)


def _utc(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    if isinstance(value, date):
        return datetime.combine(value, time.min, tzinfo=timezone.utc)
    return None


def _num(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _cursor(at: datetime, kind: str, key: int) -> str:
    return f"{at.isoformat()}|{kind}|{key}"


def _parse_cursor(value: str | None) -> tuple[datetime, str, int] | None:
    if not value:
        return None
    parts = value.split("|")
    try:
        at = datetime.fromisoformat(parts[0])
    except ValueError:
        return None
    at = _utc(at)
    if len(parts) == 3 and parts[2].lstrip("-").isdigit():
        return at, parts[1], int(parts[2])
    return at, "\uffff", 2**62  # a bare timestamp: everything at or after it is excluded


def build_timeline(db: Session, patient_id: int, clinic_id: int, *, before: str | datetime | None = None,
                   limit: int = 50, doctor_id: int | None = None) -> dict:
    """Newest first, in one exact total order (event time, kind, source id).

    Each source is bounded and ordered by the same expression that dates its event, inclusively,
    and the cursor carries (time, kind, id), so no event is lost or repeated across pages, ties
    included (Fable P360 F3: a lab dated by collected_at but bounded by created_at, and a
    timestamp-only cursor, dropped events at every page size).
    """
    cursor = _parse_cursor(before.isoformat() if isinstance(before, datetime) else before)
    bound = cursor[0] if cursor else None
    events: list[tuple[tuple, dict]] = []

    def keep(at: Any, kind: str, key: int, ref: dict, **data: Any) -> None:
        when = _utc(at)
        if when is None:
            return
        order = (when, kind, key)
        if cursor is not None and order >= cursor:
            return
        events.append((order, {"at": when, "kind": kind, "ref": ref, **{k: v for k, v in data.items() if v is not None}}))

    def rows(query, when):
        if bound is not None:
            query = query.filter(when <= bound)
        return query.order_by(when.desc()).limit(_PER_SOURCE).all()

    for p in rows(db.query(RehabPlan).filter(RehabPlan.patient_id == patient_id, RehabPlan.clinic_id == clinic_id), RehabPlan.created_at):
        keep(p.created_at, "plan_created", p.id, {"plan_id": p.id}, status=p.status, version=p.version_number)
    for p in rows(db.query(RehabPlan).filter(RehabPlan.patient_id == patient_id, RehabPlan.clinic_id == clinic_id,
                                             RehabPlan.approved_at.isnot(None)), RehabPlan.approved_at):
        keep(p.approved_at, "plan_approved", p.id, {"plan_id": p.id}, version=p.version_number)
    for j in rows(db.query(PlanGenerationJob).filter(PlanGenerationJob.patient_id == patient_id, PlanGenerationJob.clinic_id == clinic_id), PlanGenerationJob.created_at):
        keep(j.created_at, "generation", abs(hash(j.id)) % (2**61), {"job_id": j.id, "plan_id": j.plan_id}, status=j.status, outcome=j.outcome)
    for v in rows(db.query(PatientVitalSign).filter(PatientVitalSign.patient_id == patient_id), PatientVitalSign.recorded_at):
        keep(v.recorded_at, "vital_signs", v.id, {"vital_id": v.id},
             values={k: _num(getattr(v, k)) for k, _u in VITAL_PARAMETERS if getattr(v, k) is not None})
    lab_at = func.coalesce(PatientLabResult.collected_at, PatientLabResult.created_at)
    for lab in rows(db.query(PatientLabResult).filter(PatientLabResult.patient_id == patient_id), lab_at):
        keep(lab.collected_at or lab.created_at, "laboratory_result", lab.id, {"lab_id": lab.id}, test=lab.test_name,
             value=str(lab.value), unit=lab.unit, abnormal_direction=lab.abnormal_direction)
    med = db.query(PatientMedication).filter(PatientMedication.patient_id == patient_id, PatientMedication.clinic_id == clinic_id)
    for m in rows(med, PatientMedication.created_at):
        keep(m.created_at, "medication_recorded", m.id, {"medication_id": m.id}, drug=m.drug_name or m.medication_name,
             dose=m.dose, frequency=m.frequency, source=m.source)
    for m in rows(med.filter(PatientMedication.is_active.is_(False), PatientMedication.updated_at.isnot(None)), PatientMedication.updated_at):
        keep(m.updated_at, "medication_stopped", m.id, {"medication_id": m.id}, drug=m.drug_name or m.medication_name)
    log_at = func.coalesce(DailyLog.created_at, cast(DailyLog.log_date, DateTime))
    for log in rows(db.query(DailyLog).filter(DailyLog.patient_id == patient_id), log_at):
        keep(log.created_at or log.log_date, "symptom_entry", log.id, {"daily_log_id": log.id}, pain=log.pain_score, day=str(log.log_date))
    task_at = func.coalesce(DailyTask.completed_at, DailyTask.created_at)
    for task in rows(db.query(DailyTask).filter(DailyTask.patient_id == patient_id, DailyTask.clinic_id == clinic_id,
                                                DailyTask.red_flag_triggered.is_(True)), task_at):
        keep(task.completed_at or task.created_at, "session_flagged", task.id, {"task_id": task.id, "plan_id": task.plan_id},
             exercise=task.exercise_name, reviewed=bool(task.clinician_reviewed_at))
    # The patient's notices addressed to THIS doctor, as the chart's alerts are read (Fable P360 F6):
    # not every recipient's copy, and the same set under strict RLS as without it.
    notices = db.query(Notification).filter(Notification.patient_id == patient_id, ac.not_migration_backfill())
    if doctor_id is not None:
        notices = notices.filter(Notification.user_id == doctor_id)
    for n in rows(notices, Notification.created_at):
        keep(n.created_at, "alert" if n.priority in ("critical", "high") else "notification", n.id, {"notification_id": n.id},
             priority=n.priority, type=n.notification_type, resolved=bool(n.is_resolved))
    team_ids = [t.id for t in db.query(MdtTeam.id).filter(MdtTeam.patient_id == patient_id, MdtTeam.clinic_id == clinic_id).all()]
    if team_ids:
        for mt in rows(db.query(MdtMeeting).filter(MdtMeeting.team_id.in_(team_ids)), MdtMeeting.meeting_date):
            keep(mt.meeting_date, "mdt_meeting", mt.id, {"meeting_id": mt.id}, status=mt.status,
                 decisions=len(mt.decisions or []) if isinstance(mt.decisions, list) else None)
    visit_at = func.coalesce(NurseVisit.completed_at, cast(NurseVisit.scheduled_date, DateTime))
    for nv in rows(db.query(NurseVisit).filter(NurseVisit.patient_id == patient_id), visit_at):
        keep(nv.completed_at or nv.scheduled_date, "home_visit", nv.id, {"visit_id": nv.id}, status=nv.status, visit_type=nv.visit_type)
    for tc in rows(db.query(TeleconsultSession).filter(TeleconsultSession.patient_id == patient_id), TeleconsultSession.scheduled_at):
        keep(tc.scheduled_at, "teleconsultation", tc.id, {"session_id": tc.id}, status=tc.status)
    for oa in rows(db.query(OutcomeAssessment).filter(OutcomeAssessment.patient_id == patient_id), OutcomeAssessment.assessed_at):
        keep(oa.assessed_at, "outcome_assessment", oa.id, {"assessment_id": oa.id}, tool=oa.assessment_tool,
             score=_num(oa.score_value), max=_num(oa.score_max), unit=oa.score_unit)
    for ce in rows(db.query(PatientClinicalEntry).filter(PatientClinicalEntry.patient_id == patient_id,
                                                         PatientClinicalEntry.clinic_id == clinic_id), PatientClinicalEntry.recorded_at):
        keep(ce.recorded_at, "clinical_entry", ce.id, {"entry_id": ce.id, "field": ce.field}, state=ce.state, version=ce.version, source=ce.source)

    events.sort(key=lambda item: item[0], reverse=True)
    size = max(1, min(limit, 200))
    page = events[:size]
    more = len(events) > len(page)
    out = []
    for order, event in page:
        event["at"] = event["at"].isoformat()
        out.append(event)
    last = page[-1][0] if page else None
    return {"events": out, "next_before": _cursor(*last) if more and last else None}


def build_series(db: Session, patient_id: int, clinic_id: int, *, days: int = 90) -> dict:
    """Recorded measurements for charts; each point carries its timestamp and its source id."""
    since = datetime.now(timezone.utc) - timedelta(days=max(1, min(days, 730)))
    vitals: dict[str, dict] = {name: {"parameter": name, "unit": unit, "points": []} for name, unit in VITAL_PARAMETERS}
    for v in (
        db.query(PatientVitalSign)
        .filter(PatientVitalSign.patient_id == patient_id, PatientVitalSign.recorded_at >= since)
        .order_by(PatientVitalSign.recorded_at.asc())
        .all()
    ):
        at = _utc(v.recorded_at)
        for name, _unit in VITAL_PARAMETERS:
            value = _num(getattr(v, name))
            if value is not None and at is not None:
                vitals[name]["points"].append({"at": at.isoformat(), "value": value, "vital_id": v.id})

    per_day: dict[str, dict] = defaultdict(lambda: {"prescribed": 0, "completed": 0, "flagged": 0})
    for t in (
        db.query(DailyTask)
        .filter(DailyTask.patient_id == patient_id, DailyTask.clinic_id == clinic_id, DailyTask.scheduled_date >= since.date(),
                DailyTask.scheduled_date <= datetime.now(timezone.utc).date())
        .all()
    ):
        day = per_day[t.scheduled_date.isoformat()]
        day["prescribed"] += 1
        if t.status in ("completed", "flagged"):
            day["completed"] += 1
        if t.red_flag_triggered:
            day["flagged"] += 1

    outcomes: dict[tuple[str, str | None, str | None], dict] = {}
    for oa in (
        db.query(OutcomeAssessment)
        .filter(OutcomeAssessment.patient_id == patient_id)
        .order_by(OutcomeAssessment.assessed_at.asc())
        .all()
    ):
        # one series per measurement scale: a tool measured with another maximum or unit is another series
        key = (oa.assessment_tool, oa.body_region, oa.side, oa.score_unit, _num(oa.score_max))
        series = outcomes.setdefault(key, {"tool": oa.assessment_tool, "body_region": oa.body_region, "side": oa.side,
                                           "unit": oa.score_unit, "max": _num(oa.score_max), "points": []})
        at = _utc(oa.assessed_at)
        if at is not None:
            series["points"].append({"at": at.isoformat(), "value": _num(oa.score_value), "assessment_id": oa.id,
                                     "type": oa.assessment_type})

    pain = [
        {"at": _utc(log.log_date).isoformat(), "value": float(log.pain_score), "daily_log_id": log.id}
        for log in db.query(DailyLog)
        .filter(DailyLog.patient_id == patient_id, DailyLog.log_date >= since.date(), DailyLog.pain_score.isnot(None))
        .order_by(DailyLog.log_date.asc())
        .all()
    ]
    return {
        "since": since.isoformat(),
        "vitals": [s for s in vitals.values() if s["points"]],
        "adherence": [{"day": d, **v} for d, v in sorted(per_day.items())],
        "outcomes": list(outcomes.values()),
        "pain": {"unit": "0-10", "points": pain},
    }
