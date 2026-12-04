"""C5-7: generation reads the chart once and never loads the patient's name.

At 158f200 `assemble_patient360_snapshot` first called `SqlPatientRepo.get_for_generation`, which read
the patient row JOINED to `users` (decrypting the full name into `PatientSnapshot.display_name`), the
baseline, the allergies and the current labs, and built allergy, comorbidity and ICD-10 lists -- and then
read the patient row, baseline, allergies and labs again itself. Of the first read it used diagnosis, sex,
age and the history context; the name and the three lists had no reader. Measured here on SQLite through
the real models: SELECTs per table, and SELECTs of the encrypted name column (each a decryption).

HX F-G14 (assignment): the snapshot's own assignment check is not a repeat of the route's. The route
checks before the enqueue transaction and its locks; an unassignment can commit in between, and the
snapshot refuses on the state it reads.
"""
from __future__ import annotations

import asyncio
import re
from collections import Counter
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from tests._reference_rows import seed
from sqlalchemy import event

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.database import Base
import app.db.database as shared_database
from app.features.plan_generation.domain.errors import TenancyViolation
from app.features.plan_generation.infrastructure import patient_context_snapshot as snapshots
from app.features.plan_generation.infrastructure import patient_repo
from app.models.baseline_assessment import BaselineAssessment
from app.models.clinic import Clinic
from app.models.daily_log import DailyLog
from app.models.doctor_patient import DoctorPatient
from app.models.patient import Patient
from app.models.patient_allergy import PatientAllergy
from app.models.patient_lab_result import PatientLabResult
from app.models.user import User
from tests.conftest_sqlite_helper import create_all_sqlite_safe

_DOCTOR, _PATIENT_USER, _CLINIC = 9601, 9602, 96
_NAME = "Zuhra Private-Testname"


@pytest.fixture()
def db(monkeypatch):
    # A private database per test: on the process-wide test engine the first
    # test's committed patient (user 9602, clinic 96) outlived it and the second
    # test's identical enrollment collided with the database-held identity
    # (patients user_id+clinic_id unique, v1211) - an order-dependent error.
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_all_sqlite_safe(engine, Base)
    assert engine is not shared_database.engine
    session = sessionmaker(bind=engine)()

    async def inline(func):
        return func()

    monkeypatch.setattr(snapshots, "db_in_thread", inline)
    monkeypatch.setattr(patient_repo, "db_in_thread", inline)
    try:
        session.merge(Clinic(id=_CLINIC, name="Chart-once clinic", slug="chart-once"))
        # baseline_assessments.clinic_id and daily_logs.clinic_id exist only in the
        # migrated schema, with DEFAULT 1 and a foreign key to clinics: an ORM insert
        # (which does not know the column) lands in clinic 1, so clinic 1 must exist.
        seed(session, clinics=[1])
        session.merge(User(id=_DOCTOR, role="doctor", phone_verified=True))
        patient_user = session.merge(User(id=_PATIENT_USER, role="patient", phone_verified=True))
        patient_user.full_name = _NAME
        session.flush()
        patient = Patient(user_id=_PATIENT_USER, clinic_id=_CLINIC, enrollment_status="active",
                          diagnosis="recorded diagnosis", date_of_birth=date(1970, 1, 1), gender_identity="female")
        session.add(patient)
        session.flush()
        session.add(DoctorPatient(clinic_id=_CLINIC, patient_id=patient.id, doctor_id=_DOCTOR,
                                  role="specialist", status="active"))
        session.add(BaselineAssessment(patient_id=patient.id, primary_diagnosis="recorded baseline",
                                       functional_level="assisted", comorbidities=["recorded comorbidity"],
                                       diagnosis_icd10="I63.9"))
        session.add(PatientAllergy(patient_id=patient.id, allergy_type="DRUG", allergen="recorded allergen"))
        session.add(PatientLabResult(patient_id=patient.id, test_name="potassium", value=Decimal("4.1"),
                                     unit="mmol/L", is_current=True,
                                     collected_at=datetime(2026, 9, 1, tzinfo=timezone.utc)))
        session.add(DailyLog(patient_id=patient.id, log_date=date(2026, 9, 2), pain_score=3))
        session.commit()
        yield session, patient.id, engine
    finally:
        session.rollback()
        session.close()
        engine.dispose()


def _first_from(statement: str) -> str:
    found = re.search(r"\bFROM\s+([a-z_]+)", statement)
    return found.group(1) if found else ""


def test_each_chart_table_is_read_once_and_no_name_is_loaded(db):
    session, patient_id, engine = db
    statements: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        snapshot = asyncio.run(snapshots.assemble_patient360_snapshot(
            session, patient_id=patient_id, clinic_id=_CLINIC, doctor_id=_DOCTOR
        ))
    finally:
        event.remove(engine, "before_cursor_execute", record)

    reads = Counter(_first_from(s) for s in statements)
    tables = ("patients", "baseline_assessments", "patient_allergies", "patient_lab_results", "daily_logs")
    measured = {
        "reads": {table: reads[table] for table in tables},
        "users_selects": sum(1 for s in statements if re.search(r"\busers\b", s)),
        # EncryptedString decrypts every value a SELECT fetches: a select of the
        # name column is a decryption of the name.
        "name_column_selects": sum(1 for s in statements if "encrypted_full_name" in s),
    }
    assert measured == {"reads": dict.fromkeys(tables, 1), "users_selects": 0, "name_column_selects": 0}, measured
    # The chart still arrives whole: profile, baseline (with the ICD-10), allergy, lab, history.
    by_id = {row["source_id"]: row["text"] for row in snapshot["sources"]}
    assert "Diagnosis (as recorded): recorded diagnosis" in by_id["patient360:profile"]
    assert any(key.startswith("patient360:baseline:") and "I63.9" in text for key, text in by_id.items())
    assert any(key.startswith("patient360:allergy:") for key in by_id)
    assert any(key.startswith("patient360:lab:") for key in by_id)
    assert "patient360:context:recent_daily_logs" in by_id
    assert _NAME not in str(snapshot)


def test_an_unassignment_after_the_route_check_is_refused_by_the_snapshot(db):
    """HX F-G14: the second assignment check reads state that can change after the first."""
    session, patient_id, engine = db
    from app.api.deps.patient_access import assert_patient_access

    doctor = session.get(User, _DOCTOR)
    assert_patient_access(session, doctor, patient_id, _CLINIC)  # the route's check passes
    # ... and the assignment ends before the enqueue transaction reads the chart.
    session.query(DoctorPatient).filter(DoctorPatient.patient_id == patient_id).update({"status": "completed"})
    session.commit()
    with pytest.raises(TenancyViolation):
        asyncio.run(snapshots.assemble_patient360_snapshot(
            session, patient_id=patient_id, clinic_id=_CLINIC, doctor_id=_DOCTOR
        ))
