"""Aggregated patient-chart builder for the doctor patient-detail page.

The doctor chart needs real clinical state — active medications, recent
symptom logs, unresolved clinical alerts, and the MDT coordinator — not the
single-plan blob the page previously derived everything from. Each source is
queried from its own table so the medication list, last symptom, and MDT owner
reflect the patient record rather than one plan's snapshot.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Integer, cast
from sqlalchemy.orm import Session

from app.models.daily_log import DailyLog
from app.models.baseline_assessment import BaselineAssessment
from app.models.patient_allergy import PatientAllergy
from app.models.patient_lab_result import PatientLabResult
from app.models.daily_task import DailyTask
from app.models.mdt import MdtTeam
from app.models.notification import Notification
from app.models.patient import Patient
from app.models.patient_medication import PatientMedication
from app.models.user import User
from app.schemas.responses import (
    ChartAlert,
    ChartContextEntry,
    ChartMdtOwner,
    ChartMedication,
    ChartSymptom,
    ChartTaskExecution,
    PatientChart,
)
from app.services.notification_templates import render, resolve_user_lang
from app.services import alert_compat as ac

_RECENT_SYMPTOM_LIMIT = 5
_RECENT_TASK_EXECUTION_LIMIT = 20


def _as_utc(value: datetime | None) -> datetime | None:
    """Return a timezone-aware UTC instant across SQLite and PostgreSQL drivers."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def build_patient_chart(
    db: Session,
    patient: Patient,
    clinic_id: int,
    *,
    doctor_id: int | None = None,
    lang: str | None = None,
    alerts_db: Session | None = None,
) -> PatientChart:
    """Assemble the real clinical chart for an already tenancy-resolved patient.

    ``patient`` must already be confirmed inside ``clinic_id`` (resolved via
    ``get_patient_or_404``) and owned by the requesting doctor. Alert title/body
    are localized via the notification template registry; ``lang`` overrides the
    doctor's stored ``preferred_language``.
    """
    alert_lang = lang or resolve_user_lang(db, doctor_id)
    medications = _build_medications(db, patient.id, clinic_id)
    recent_symptoms = _build_symptoms(db, patient.id)
    # alerts_db: a session that sees every recipient's alerts for this patient (MDT record).
    alerts = _build_alerts(alerts_db or db, patient.id, alert_lang)
    mdt_owner = _build_mdt_owner(db, patient.id, clinic_id)
    recent_task_executions = _build_task_executions(db, patient.id, clinic_id)
    clinical_context, rehabilitation_context = _build_context(db, patient, clinic_id)

    return PatientChart(
        patient_id=patient.id,
        medications=medications,
        active_medication_count=sum(1 for m in medications if m.is_active),
        recent_symptoms=recent_symptoms,
        last_symptom=recent_symptoms[0] if recent_symptoms else None,
        alerts=alerts,
        alert_count=len(alerts),
        mdt_owner=mdt_owner,
        recent_task_executions=recent_task_executions,
        clinical_context=clinical_context,
        rehabilitation_context=rehabilitation_context,
    )


_REHABILITATION_FIELDS = (
    "functional_level",
    "mobility_status",
    "baseline_pain",
    "baseline_function",
    "patient_goals",
    "clinical_goals",
    "expected_duration_weeks",
    "expected_duration_months",
    "modified_rankin_scale",
    "modified_ashworth_scale",
    "barthel_index",
    "borg_dyspnea_baseline",
    "sitting_balance_seconds",
    "standing_balance_seconds",
    "transfer_level",
    "walking_distance_meters",
    "walking_aid",
    "bladder_status",
)
_CLINICAL_FIELDS = (
    "primary_diagnosis",
    "diagnosis_icd10",
    "diagnosis_date",
    "diagnosis_details",
    "secondary_diagnoses",
    "red_flags",
    "red_flags_notes",
    "absolute_contraindications",
    "relative_contraindications",
    "comorbidities",
    "comorbidities_details",
    "medications",
    "safety_thresholds",
    "stroke_specific",
    "cardiac_specific",
)


def _build_context(db: Session, patient: Patient, clinic_id: int):
    """Dated chart facts for explicit review; no diagnosis or acute-risk inference.

    These source tables use globally unique patient IDs, without clinic columns.
    Revalidate the enrollment before any source-table read, including callers
    outside the normal authenticated chart route.
    """
    if patient.clinic_id != clinic_id:
        raise ValueError("Patient context does not belong to the requested clinic")
    clinical: list[ChartContextEntry] = []
    rehab: list[ChartContextEntry] = []
    baseline = (
        db.query(BaselineAssessment).filter(BaselineAssessment.patient_id == patient.id).first()
    )
    if patient.diagnosis:
        clinical.append(
            ChartContextEntry(
                field="diagnosis",
                value=patient.diagnosis,
                field_state="present",
                source="patient_record",
                observed_at=_as_utc(patient.updated_at),
            )
        )
    if baseline:
        for fields, target in ((_CLINICAL_FIELDS, clinical), (_REHABILITATION_FIELDS, rehab)):
            for field in fields:
                value = getattr(baseline, field, None)
                if value is None or value == "" or value == [] or value == {}:
                    continue
                target.append(
                    ChartContextEntry(
                        field=field,
                        value=value.isoformat() if isinstance(value, datetime) else value,
                        field_state="present",
                        source="baseline_assessment",
                        observed_at=_as_utc(baseline.updated_at),
                    )
                )
    for row in (
        db.query(PatientAllergy)
        .filter(PatientAllergy.patient_id == patient.id)
        .order_by(PatientAllergy.id)
        .all()
    ):
        clinical.append(
            ChartContextEntry(
                field="allergy",
                field_state="present",
                value={
                    "allergen": row.allergen,
                    "allergy_type": row.allergy_type,
                    "severity": row.severity,
                },
                source="allergy_record",
                observed_at=_as_utc(row.reported_at),
            )
        )
    for row in (
        db.query(PatientLabResult)
        .filter(PatientLabResult.patient_id == patient.id, PatientLabResult.is_current.is_(True))
        .order_by(PatientLabResult.id)
        .all()
    ):
        clinical.append(
            ChartContextEntry(
                field="investigation",
                field_state="present",
                value={
                    "test_name": row.test_name,
                    "value": str(row.value),
                    "unit": row.unit,
                    "reference_min": str(row.reference_min)
                    if row.reference_min is not None
                    else None,
                    "reference_max": str(row.reference_max)
                    if row.reference_max is not None
                    else None,
                    "is_abnormal": row.is_abnormal,
                    "abnormal_direction": row.abnormal_direction,
                    "notes": row.notes,
                },
                source="current_laboratory_result",
                observed_at=_as_utc(row.collected_at),
            )
        )
    if patient.has_caregiver or patient.caregiver_relationship:
        rehab.append(
            ChartContextEntry(
                field="caregiver_support",
                field_state="present",
                value={
                    "has_caregiver": patient.has_caregiver,
                    "caregiver_relationship": patient.caregiver_relationship,
                },
                source="patient_record",
                observed_at=_as_utc(patient.updated_at),
            )
        )
    return clinical, rehab


def _recording_source(task: DailyTask) -> str:
    """Derive a label only from durable completion provenance fields."""
    if task.assisted_by_caregiver_link_id is not None or task.caregiver_logged_at is not None:
        return "caregiver"
    if task.offline_completed:
        return "offline_patient"
    return "patient"


def _build_task_executions(
    db: Session, patient_id: int, clinic_id: int
) -> list[ChartTaskExecution]:
    rows = (
        db.query(DailyTask)
        .filter(
            DailyTask.patient_id == patient_id,
            DailyTask.clinic_id == clinic_id,
            DailyTask.status.in_(("completed", "flagged")),
        )
        .order_by(DailyTask.completed_at.desc(), DailyTask.id.desc())
        .limit(_RECENT_TASK_EXECUTION_LIMIT)
        .all()
    )
    return [
        ChartTaskExecution(
            task_id=row.id,
            plan_id=row.plan_id,
            plan_exercise_id=row.plan_exercise_id,
            exercise_name=row.exercise_name,
            scheduled_date=row.scheduled_date,
            status=row.status,
            prescribed_sets=row.prescribed_sets,
            prescribed_reps=row.prescribed_reps,
            prescribed_duration_minutes=row.prescribed_duration_minutes,
            completed_sets=row.completed_sets,
            completed_reps=row.completed_reps,
            completed_duration_minutes=row.completed_duration_minutes,
            pain_level_before=row.pain_level_before,
            pain_level_after=row.pain_level_after,
            difficulty_rating=row.difficulty_rating,
            completed_at=_as_utc(row.completed_at),
            recording_source=_recording_source(row),
            assistance_level=row.assistance_level,
            red_flag_triggered=bool(row.red_flag_triggered),
            clinician_reviewed_at=_as_utc(row.clinician_reviewed_at),
            clinician_review_disposition=row.clinician_review_disposition,
        )
        for row in rows
    ]


def _build_medications(db: Session, patient_id: int, clinic_id: int) -> list[ChartMedication]:
    rows = (
        db.query(PatientMedication)
        .filter(
            PatientMedication.patient_id == patient_id,
            PatientMedication.clinic_id == clinic_id,
        )
        .order_by(
            PatientMedication.is_active.desc(),
            PatientMedication.created_at.desc(),
        )
        .all()
    )
    return [
        ChartMedication(
            drug_name=row.drug_name or row.medication_name or "—",
            dose=row.dose,
            frequency=row.frequency,
            drug_class=row.drug_class,
            indication=row.intended_indication,
            is_active=bool(row.is_active),
        )
        for row in rows
    ]


def _build_symptoms(db: Session, patient_id: int) -> list[ChartSymptom]:
    # DailyLog has no clinic_id; patient_id is already clinic-scoped.
    rows = (
        db.query(DailyLog)
        .filter(DailyLog.patient_id == patient_id)
        .order_by(DailyLog.log_date.desc(), DailyLog.created_at.desc())
        .limit(_RECENT_SYMPTOM_LIMIT)
        .all()
    )
    return [
        ChartSymptom(
            log_date=row.log_date,
            pain_score=row.pain_score,
            pain_location=row.pain_location,
            fatigue_level=row.fatigue_level,
            has_swelling=row.has_swelling,
            flare_type=row.flare_type,
            notes=row.pain_notes or row.notes,
        )
        for row in rows
    ]


def _build_alerts(db: Session, patient_id: int, lang: str) -> list[ChartAlert]:
    notif_patient_id = cast(Notification.template_params["patient_id"].astext, Integer)
    # Exclude rows imported by the v979/v980 backfill (mirrors the doctor
    # dashboard query). A live alert raised by the patient is not history and
    # belongs on the chart.
    live = ac.not_migration_backfill()
    rows = (
        db.query(Notification)
        .filter(
            notif_patient_id == patient_id,
            Notification.is_resolved.is_(False),
            live,
        )
        .order_by(Notification.created_at.desc())
        .all()
    )
    alerts: list[ChartAlert] = []
    for row in rows:
        # Render localized strings from the template registry; falls back to the
        # stored title/body for legacy rows without a template_key.
        title, body = render(
            row.template_key,
            lang,
            row.template_params,
            fallback_title=row.title or "",
            fallback_body=row.body or "",
        )
        alerts.append(
            ChartAlert(
                id=row.id,
                title=title,
                body=body,
                priority=row.priority or "normal",
                notification_type=row.notification_type,
                created_at=row.created_at,
            )
        )
    return alerts


def _build_mdt_owner(db: Session, patient_id: int, clinic_id: int) -> Optional[ChartMdtOwner]:
    team = (
        db.query(MdtTeam)
        .filter(
            MdtTeam.patient_id == patient_id,
            MdtTeam.clinic_id == clinic_id,
            MdtTeam.is_active.is_(True),
        )
        .order_by(MdtTeam.created_at.desc())
        .first()
    )
    if not team:
        return None

    lead = (
        db.query(User).filter(User.id == team.lead_doctor_id).first()
        if team.lead_doctor_id
        else None
    )
    return ChartMdtOwner(
        name=lead.full_name if lead else None,
        role="lead",
        team_name=team.team_name,
    )
