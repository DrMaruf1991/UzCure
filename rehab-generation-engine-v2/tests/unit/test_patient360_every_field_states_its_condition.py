"""Patient 360 R1/R2 (directive 2026-10-18 §4): the server states every chart field's condition.

Measured on staging 2026-10-18 (Astra P360-01, API 8cb4fb4a, patients 166-169): the chart
endpoint returned ``clinical_context: []`` and ``rehabilitation_context: []`` for every patient
because ``patient_chart_service._build_context`` emitted a row only for a value it found and
only ever with ``field_state="present"``; the web client then padded 37 identical "Unknown"
rows (47 % of the page). "Not recorded", "Not assessed", "Pending verification", "Not
applicable" and "Unavailable" existed nowhere a doctor could state them.

The owner of a field's condition is the server. Every field of the chart vocabulary is
returned with a state: ``present`` when a record holds a value, ``not_recorded`` when nothing
does, and the doctor's own statement (with its reason, author and version) when one exists in
``patient_clinical_entries``.
"""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.db.database import Base, SessionLocal, engine
from app.models.clinic import Clinic
from app.models.patient import Patient
from app.models.user import User
from tests.conftest_sqlite_helper import create_all_sqlite_safe


@pytest.fixture(autouse=True)
def _schema():
    create_all_sqlite_safe(engine, Base)


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


def _patient(db, *, diagnosis=None):
    tag = uuid4().hex[:8]
    clinic = Clinic(name="C", slug=f"c-{tag}", city="Tashkent", is_active=True)
    db.add(clinic); db.commit()
    doctor = User(role="doctor", is_active=True, full_name="Dr D")
    user = User(role="patient", is_active=True, full_name="Pat")
    db.add_all([doctor, user]); db.commit()
    patient = Patient(clinic_id=clinic.id, user_id=user.id, diagnosis=diagnosis, primary_language="ru", enrollment_status="active")
    db.add(patient); db.commit()
    return clinic, doctor, patient


def test_the_vocabulary_is_one_module_and_states_every_directive_condition():
    from app.schemas import chart_vocabulary as v

    for state in ("present", "not_recorded", "not_assessed", "pending_verification", "not_applicable", "unavailable", "withheld", "stale"):
        assert state in v.CHART_FIELD_STATES, state
    assert set(v.DOCTOR_STATED_STATES) <= set(v.CHART_FIELD_STATES)
    # a doctor adds a value (present) or states a condition; the system-only states are never stated by hand
    assert "present" in v.DOCTOR_STATED_STATES
    assert not {"withheld", "stale"} & set(v.DOCTOR_STATED_STATES)
    assert "not_applicable" in v.REASON_REQUIRED_STATES
    # every field belongs to exactly one group and one domain (the tab that shows it)
    fields = list(v.CLINICAL_FIELDS) + list(v.REHABILITATION_FIELDS)
    assert len(fields) == len(set(fields))
    assert set(fields) == set(v.FIELD_DOMAIN)
    for required in ("present_illness", "medical_history", "surgical_history", "family_history", "social_history",
                     "hospitalizations", "procedures", "discharge_summary", "risk_factors", "problem_list",
                     "diagnosis_severity", "diagnosis_stage", "diagnosis_laterality", "precautions",
                     "escalation_plan", "nutrition", "hydration", "swallowing", "cognition", "adl_status"):
        assert required in fields, required


def test_a_patient_with_no_records_gets_every_field_as_not_recorded(db):
    from app.schemas import chart_vocabulary as v
    from app.services.patient_chart_service import _build_context

    clinic, _doctor, patient = _patient(db)
    clinical, rehab = _build_context(db, patient, clinic.id)
    by_field = {e.field: e for e in clinical + rehab}
    assert set(by_field) >= set(v.CLINICAL_FIELDS) | set(v.REHABILITATION_FIELDS)
    assert {e.field_state for e in by_field.values()} == {"not_recorded"}
    assert all(e.value is None for e in by_field.values())
    assert all(e.source == "none" for e in by_field.values())


def test_a_recorded_value_is_present_and_a_doctor_statement_wins_with_its_reason_and_author(db):
    from app.features.patient360.application.clinical_entries import record_entry
    from app.services.patient_chart_service import _build_context

    clinic, doctor, patient = _patient(db, diagnosis="Left MCA stroke")
    clinical, _rehab = _build_context(db, patient, clinic.id)
    diag = next(e for e in clinical if e.field == "diagnosis")
    assert diag.field_state == "present" and diag.value == "Left MCA stroke" and diag.source == "patient_record"

    first = record_entry(db, patient=patient, clinic_id=clinic.id, field="surgical_history",
                         state="not_applicable", value=None, reason="No operations in this episode",
                         source="clinician", recorded_by=doctor)
    second = record_entry(db, patient=patient, clinic_id=clinic.id, field="surgical_history",
                          state="present", value={"text": "Appendicectomy 2009"}, reason=None,
                          source="clinician", recorded_by=doctor)
    db.flush()
    assert second.version == 2 and second.supersedes_id == first.id and first.is_current is False

    clinical, _ = _build_context(db, patient, clinic.id)
    surgical = next(e for e in clinical if e.field == "surgical_history")
    assert surgical.field_state == "present" and surgical.value == {"text": "Appendicectomy 2009"}
    assert surgical.source == "clinician" and surgical.recorded_by_name == "Dr D" and surgical.version == 2

    third = record_entry(db, patient=patient, clinic_id=clinic.id, field="family_history",
                         state="pending_verification", value={"text": "Father: stroke at 60 (patient's account)"},
                         reason="To be confirmed with the GP record", source="patient_reported", recorded_by=doctor)
    db.flush()
    clinical, _ = _build_context(db, patient, clinic.id)
    family = next(e for e in clinical if e.field == "family_history")
    assert (family.field_state, family.reason, family.source) == ("pending_verification", "To be confirmed with the GP record", "patient_reported")
    assert family.value == {"text": "Father: stroke at 60 (patient's account)"}  # a pending value is shown as pending, not hidden
    assert third.recorded_at.tzinfo is not None or isinstance(third.recorded_at, datetime)


def test_not_applicable_requires_a_reason_and_present_requires_a_value(db):
    from app.features.patient360.application.clinical_entries import EntryRefused, record_entry

    clinic, doctor, patient = _patient(db)
    with pytest.raises(EntryRefused):
        record_entry(db, patient=patient, clinic_id=clinic.id, field="nutrition", state="not_applicable",
                     value=None, reason="", source="clinician", recorded_by=doctor)
    with pytest.raises(EntryRefused):
        record_entry(db, patient=patient, clinic_id=clinic.id, field="nutrition", state="present",
                     value=None, reason=None, source="clinician", recorded_by=doctor)
    with pytest.raises(EntryRefused):
        record_entry(db, patient=patient, clinic_id=clinic.id, field="no_such_field", state="present",
                     value={"text": "x"}, reason=None, source="clinician", recorded_by=doctor)
    with pytest.raises(EntryRefused):
        record_entry(db, patient=patient, clinic_id=clinic.id, field="nutrition", state="invented_state",
                     value=None, reason="r", source="clinician", recorded_by=doctor)


def test_identity_and_care_team_are_on_the_chart(db):
    from app.models.doctor_patient import DoctorPatient
    from app.services.patient_chart_service import build_patient_chart

    clinic, doctor, patient = _patient(db)
    patient.gender_identity = "female"
    patient.date_of_birth = datetime(1960, 5, 17).date()
    db.add(DoctorPatient(clinic_id=clinic.id, patient_id=patient.id, doctor_id=doctor.id, role="specialist", status="active"))
    db.flush()
    chart = build_patient_chart(db, patient, clinic.id, doctor_id=doctor.id, lang="en")
    assert chart.identity.gender_as_recorded == "female"
    assert chart.identity.date_of_birth == "1960-05-17" and chart.identity.age_years >= 66
    assert chart.identity.primary_language == "ru" and chart.identity.enrollment_status == "active"
    roles = {(m.role, m.name) for m in chart.care_team}
    assert ("specialist", "Dr D") in roles
    assert chart.care_team[0].since is not None
