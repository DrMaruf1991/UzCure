"""/patients/me response must not leak doctor's internal user_id.

Pre-fix: response carried `doctor_id` (doctor's User.id) — patient could
enumerate doctor accounts. Fixed by replacing with `doctor_name` and
removing `doctor_id` from `PatientResponse` schema.
"""
from __future__ import annotations

import os
from tests.fixture_schema import create_tables, drop_tables

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_patient_me_no_doctor_id.db")
os.environ.setdefault("ENVIRONMENT", "test")

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints.patients import _build_patient_me_response
from app.models.clinic import Clinic
from app.models.doctor_patient import DoctorPatient
from app.models.doctor_patient_assignment_event import DoctorPatientAssignmentEvent
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.user import User


engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
    expire_on_commit=False,
)


TEST_TABLES = [
    Clinic.__table__,
    User.__table__,
    Patient.__table__,
    PatientEnrollmentEvent.__table__,
    DoctorPatient.__table__,
    DoctorPatientAssignmentEvent.__table__,
]


def setup_function():
    drop_tables(engine, TEST_TABLES)
    create_tables(engine, TEST_TABLES)


def test_patient_me_returns_doctor_name_not_doctor_id():
    db = TestingSessionLocal()
    try:
        clinic = Clinic(name="C", slug="c", address="x", is_active=True)
        db.add(clinic)
        db.flush()

        patient_user = User(role="patient", is_active=True, phone="+998900000001", full_name="P U")
        doctor_user = User(role="doctor", is_active=True, phone="+998900000002", full_name="Dr Strange")
        db.add_all([patient_user, doctor_user])
        db.flush()

        patient = Patient(clinic_id=clinic.id, user_id=patient_user.id, enrollment_status="active")
        db.add(patient)
        db.flush()

        db.add(
            DoctorPatient(
                clinic_id=clinic.id,
                patient_id=patient.id,
                doctor_id=doctor_user.id,
                status="active",
                role="specialist",
            )
        )
        db.commit()

        resp = _build_patient_me_response(db=db, patient=patient, clinic_id=clinic.id)

        assert "doctor_id" not in resp, "PHI leak: patient must not see doctor's user_id"
        assert resp.get("doctor_name") == "Dr Strange"
        assert resp.get("name") == "P U"
    finally:
        db.close()


def test_patient_me_doctor_name_none_when_unassigned():
    db = TestingSessionLocal()
    try:
        clinic = Clinic(name="C", slug="c", address="x", is_active=True)
        db.add(clinic)
        db.flush()
        patient_user = User(role="patient", is_active=True, phone="+998900000003", full_name="U")
        db.add(patient_user)
        db.flush()
        patient = Patient(clinic_id=clinic.id, user_id=patient_user.id, enrollment_status="active")
        db.add(patient)
        db.commit()

        resp = _build_patient_me_response(db=db, patient=patient, clinic_id=clinic.id)

        assert "doctor_id" not in resp
        assert resp.get("doctor_name") is None
    finally:
        db.close()
