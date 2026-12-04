"""Aggregated patient-chart builder for the doctor's Patient 360 (the engine owns this file).

Carried from the host (myrehab-backend e7440918) on 2026-10-18 with the W6-3 notice-reader
change applied, so the chart can state every field's condition (Patient 360 directive §4) and
carry the patient's identity and care team (§1, §8). Each source is queried from its own table;
nothing here infers a clinical fact, defaults a value or applies a threshold.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Optional

from sqlalchemy import Integer, cast
from sqlalchemy.orm import Session

from app.features.patient360.application.clinical_entries import authors, current_entries
from app.models.baseline_assessment import BaselineAssessment
from app.models.caregiver import CaregiverLink
from app.models.daily_log import DailyLog
from app.models.daily_task import DailyTask
from app.models.doctor_patient import DoctorPatient
from app.models.mdt import MdtMember, MdtTeam
from app.models.notification import Notification
from app.models.patient import Patient
from app.models.patient_allergy import PatientAllergy
from app.models.patient_lab_result import PatientLabResult
from app.models.patient_medication import PatientMedication
from app.models.territory import TerritorialAssignment
from app.models.user import User
from app.schemas import chart_vocabulary as vocab
from app.schemas.responses import (
    ChartAlert,
    ChartCareMember,
    ChartContextEntry,
    ChartIdentity,
    ChartMdtOwner,
    ChartMedication,
    ChartSymptom,
    ChartTaskExecution,
    PatientChart,
)
from app.services import alert_compat as ac
from app.services.notification_identity import PatientNames
from app.services.notification_templates import render, resolve_user_lang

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
        identity=_build_identity(db, patient),
        care_team=_build_care_team(db, patient, clinic_id),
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


# --------------------------------------------------------------------------- identity


def _age_years(born: date | None, today: date | None = None) -> int | None:
    if born is None:
        return None
    today = today or datetime.now(timezone.utc).date()
    years = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
    return years if years >= 0 else None


def _build_identity(db: Session, patient: Patient) -> ChartIdentity:
    user = db.query(User).filter(User.id == patient.user_id).first() if patient.user_id else None
    born = patient.date_of_birth
    if isinstance(born, datetime):
        born = born.date()
    if isinstance(born, str):
        try:
            born = date.fromisoformat(born)
        except ValueError:
            born = None
    return ChartIdentity(
        patient_id=patient.id,
        name=user.full_name if user else None,
        date_of_birth=born.isoformat() if isinstance(born, date) else None,
        age_years=_age_years(born if isinstance(born, date) else None),
        gender_as_recorded=patient.gender_identity,
        primary_language=patient.primary_language,
        enrollment_status=patient.enrollment_status,
        enrolled_at=_as_utc(patient.enrolled_at),
        external_patient_code=patient.external_patient_code,
    )


# --------------------------------------------------------------------------- care team


def _build_care_team(db: Session, patient: Patient, clinic_id: int) -> list[ChartCareMember]:
    members: list[ChartCareMember] = []
    assignments = (
        db.query(DoctorPatient)
        .filter(
            DoctorPatient.patient_id == patient.id,
            DoctorPatient.clinic_id == clinic_id,
            DoctorPatient.status == "active",
        )
        .order_by(DoctorPatient.assigned_at.asc(), DoctorPatient.id.asc())
        .all()
    )
    user_ids: set[int] = {a.doctor_id for a in assignments}
    territorial = (
        db.query(TerritorialAssignment)
        .filter(TerritorialAssignment.patient_id == patient.id, TerritorialAssignment.status == "active")
        .order_by(TerritorialAssignment.id.desc())
        .first()
    )
    if territorial is not None:
        user_ids |= {u for u in (territorial.gp_user_id, territorial.nurse_user_id) if u}
    team = (
        db.query(MdtTeam)
        .filter(MdtTeam.patient_id == patient.id, MdtTeam.clinic_id == clinic_id, MdtTeam.is_active.is_(True))
        .order_by(MdtTeam.created_at.desc())
        .first()
    )
    mdt_members = (
        db.query(MdtMember).filter(MdtMember.team_id == team.id, MdtMember.is_active.is_(True)).order_by(MdtMember.id).all()
        if team is not None
        else []
    )
    if team is not None and team.lead_doctor_id:
        user_ids.add(team.lead_doctor_id)
    user_ids |= {m.user_id for m in mdt_members if m.user_id}
    users = {u.id: u for u in db.query(User).filter(User.id.in_(list(user_ids))).all()} if user_ids else {}

    for a in assignments:
        u = users.get(a.doctor_id)
        members.append(ChartCareMember(role=a.role or "specialist", name=u.full_name if u else None, user_id=a.doctor_id,
                                       since=_as_utc(a.assigned_at or a.created_at), source="doctor_patient"))
    if territorial is not None:
        for role, uid in (("gp", territorial.gp_user_id), ("patronage_nurse", territorial.nurse_user_id)):
            if uid:
                u = users.get(uid)
                members.append(ChartCareMember(role=role, name=u.full_name if u else None, user_id=uid,
                                               since=_as_utc(getattr(territorial, "effective_from", None) or getattr(territorial, "created_at", None)),
                                               source="territorial_assignment", detail=territorial.handover_state))
    if team is not None:
        lead = users.get(team.lead_doctor_id) if team.lead_doctor_id else None
        members.append(ChartCareMember(role="mdt_lead", name=lead.full_name if lead else None, user_id=team.lead_doctor_id,
                                       since=_as_utc(team.created_at), source="mdt_team", detail=team.team_name))
        for m in mdt_members:
            if m.user_id == team.lead_doctor_id:
                continue
            members.append(ChartCareMember(role="mdt_member", name=m.name, user_id=m.user_id, since=_as_utc(m.joined_at),
                                           source="mdt_team", detail=m.specialty or m.role))
    for link in (
        db.query(CaregiverLink)
        .filter(CaregiverLink.patient_id == patient.id, CaregiverLink.is_active.is_(True))
        .order_by(CaregiverLink.id)
        .all()
    ):
        members.append(ChartCareMember(role="caregiver", name=link.caregiver_name, user_id=link.caregiver_user_id,
                                       since=_as_utc(link.accepted_at or link.created_at), source="caregiver_link",
                                       detail=link.relation_type))
    return members


# --------------------------------------------------------------------------- context (every field, with its state)

# The baseline row's fields, by chart group (chart_vocabulary names the full groups).
_BASELINE_CLINICAL = (
    "primary_diagnosis", "diagnosis_icd10", "diagnosis_date", "diagnosis_details", "secondary_diagnoses",
    "red_flags", "red_flags_notes", "absolute_contraindications", "relative_contraindications",
    "comorbidities", "comorbidities_details", "medications", "safety_thresholds", "stroke_specific", "cardiac_specific",
)
_BASELINE_REHAB = (
    "functional_level", "mobility_status", "baseline_pain", "baseline_function", "patient_goals", "clinical_goals",
    "expected_duration_weeks", "expected_duration_months", "modified_rankin_scale", "modified_ashworth_scale",
    "barthel_index", "borg_dyspnea_baseline", "sitting_balance_seconds", "standing_balance_seconds",
    "transfer_level", "walking_distance_meters", "walking_aid", "bladder_status",
)
# Kept for host tests that import the names.
_CLINICAL_FIELDS = _BASELINE_CLINICAL
_REHABILITATION_FIELDS = _BASELINE_REHAB


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _present(field: str, value: Any, source: str, observed_at: datetime | None) -> ChartContextEntry:
    return ChartContextEntry(
        field=field,
        value=value.isoformat() if isinstance(value, datetime) else value,
        field_state="present",
        source=source,
        observed_at=observed_at,
        domain=vocab.FIELD_DOMAIN.get(field),
    )


def _not_recorded(field: str) -> ChartContextEntry:
    return ChartContextEntry(field=field, value=None, field_state="not_recorded", source="none",
                             observed_at=None, domain=vocab.FIELD_DOMAIN.get(field))


def _recorded_rows(db: Session, patient: Patient) -> dict[str, list[ChartContextEntry]]:
    """The values each field's own table records (patient record, baseline, allergies, current labs)."""
    recorded: dict[str, list[ChartContextEntry]] = {}

    def add(entry: ChartContextEntry) -> None:
        recorded.setdefault(entry.field, []).append(entry)

    if patient.diagnosis:
        add(_present("diagnosis", patient.diagnosis, "patient_record", _as_utc(patient.updated_at)))
    baseline = db.query(BaselineAssessment).filter(BaselineAssessment.patient_id == patient.id).first()
    if baseline:
        for field in _BASELINE_CLINICAL + _BASELINE_REHAB:
            value = getattr(baseline, field, None)
            if _empty(value):
                continue
            add(_present(field, value, "baseline_assessment", _as_utc(baseline.updated_at)))
    for row in db.query(PatientAllergy).filter(PatientAllergy.patient_id == patient.id).order_by(PatientAllergy.id).all():
        add(_present("allergy", {"allergen": row.allergen, "allergy_type": row.allergy_type, "severity": row.severity},
                     "allergy_record", _as_utc(row.reported_at)))
    for row in (
        db.query(PatientLabResult)
        .filter(PatientLabResult.patient_id == patient.id, PatientLabResult.is_current.is_(True))
        .order_by(PatientLabResult.id)
        .all()
    ):
        add(_present(
            "investigation",
            {
                "test_name": row.test_name,
                "value": str(row.value),
                "unit": row.unit,
                "reference_min": str(row.reference_min) if row.reference_min is not None else None,
                "reference_max": str(row.reference_max) if row.reference_max is not None else None,
                "is_abnormal": row.is_abnormal,
                "abnormal_direction": row.abnormal_direction,
                "notes": row.notes,
            },
            "current_laboratory_result",
            _as_utc(row.collected_at),
        ))
    if patient.has_caregiver or patient.caregiver_relationship:
        add(_present("caregiver_support", {"has_caregiver": patient.has_caregiver, "caregiver_relationship": patient.caregiver_relationship},
                     "patient_record", _as_utc(patient.updated_at)))

    return recorded


def field_has_record(db: Session, patient: Patient, clinic_id: int, field: str) -> bool:
    """True when ``field`` holds a value in its own table: a statement may add to it, never declare it absent."""
    if patient.clinic_id != clinic_id:
        raise ValueError("Patient context does not belong to the requested clinic")
    return bool(_recorded_rows(db, patient).get(field))


def _build_context(db: Session, patient: Patient, clinic_id: int):
    """Every chart field with the condition the server states for it.

    These source tables use globally unique patient IDs, without clinic columns.
    Revalidate the enrollment before any source-table read, including callers
    outside the normal authenticated chart route.
    """
    if patient.clinic_id != clinic_id:
        raise ValueError("Patient context does not belong to the requested clinic")
    recorded = _recorded_rows(db, patient)

    # The clinician's own statements: attributed and versioned, shown beside any record (never instead of it).
    statements = current_entries(db, patient.id, clinic_id)
    names = authors(db, list(statements.values()))
    stated: dict[str, ChartContextEntry] = {}
    for field, row in statements.items():
        author = names.get(row.recorded_by)
        stated[field] = ChartContextEntry(
            field=field,
            value=row.value if row.state in vocab.VALUE_STATES else None,
            field_state=row.state,
            source=row.source,
            observed_at=_as_utc(row.recorded_at),
            domain=vocab.FIELD_DOMAIN.get(field),
            reason=row.reason,
            recorded_by_name=author.name if author else None,
            version=row.version,
            entry_id=row.id,
        )

    def rows_for(fields: tuple[str, ...]) -> list[ChartContextEntry]:
        # A RECORD IS NEVER HIDDEN BY A STATEMENT (Fable P360 F2). The rows a field's own table holds
        # are always returned; a clinician's statement about the same field is returned beside them
        # (attributed, versioned, its source kept: clinician or patient-reported). A field nothing
        # records shows the statement, or `not_recorded`.
        out: list[ChartContextEntry] = []
        for field in fields:
            rows = list(recorded.get(field, []))
            if field in stated:
                rows.append(stated[field])
            out.extend(rows or [_not_recorded(field)])
        return out

    return rows_for(vocab.CLINICAL_FIELDS), rows_for(vocab.REHABILITATION_FIELDS)


# --------------------------------------------------------------------------- the rest of the chart


def _recording_source(task: DailyTask) -> str:
    """Derive a label only from durable completion provenance fields."""
    if task.assisted_by_caregiver_link_id is not None or task.caregiver_logged_at is not None:
        return "caregiver"
    if task.offline_completed:
        return "offline_patient"
    return "patient"


def _build_task_executions(db: Session, patient_id: int, clinic_id: int) -> list[ChartTaskExecution]:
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
    names = PatientNames(db)
    for row in rows:
        # Render localized strings from the template registry; falls back to the
        # stored title/body for legacy rows without a template_key.
        # W6-3: stored without the patient's name; it is resolved for this render.
        title, body = render(
            row.template_key,
            lang,
            names.params(row.template_params, row.patient_id or patient_id, lang),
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
