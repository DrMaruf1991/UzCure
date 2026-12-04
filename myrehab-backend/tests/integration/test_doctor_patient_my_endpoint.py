from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_clinic_id, get_current_user
from app.api.endpoints.doctor_patient import router as doctor_patient_router
from app.db.database import Base, get_db
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_patient import DoctorPatient
from app.models.patient import Patient
from app.models.user import User
from tests.conftest_sqlite_helper import (
    create_all_sqlite_safe,
    drop_all_sqlite_safe,
    relax_check_constraints,
)

TEST_DATABASE_URL = "sqlite://"
engine = create_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
relax_check_constraints(engine)  # this test seeds a legacy active+ended row
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

app = FastAPI()
app.include_router(doctor_patient_router, prefix="/api/doctor-patient")

CLINIC_ID = 1
OTHER_CLINIC_ID = 2
DOCTOR_USER_ID = 501


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


def override_get_current_clinic_id():
    return CLINIC_ID


def override_get_current_user_doctor():
    return SimpleNamespace(id=DOCTOR_USER_ID, role="doctor", is_active=True)


def _seed_verified_doctor(db):
    db.merge(Clinic(id=CLINIC_ID, name="Main Clinic", slug="main-clinic", is_active=True))
    db.merge(Clinic(id=OTHER_CLINIC_ID, name="Other Clinic", slug="other-clinic", is_active=True))
    db.merge(User(id=DOCTOR_USER_ID, role="doctor", is_active=True, hashed_password="x"))
    db.merge(Doctor(user_id=DOCTOR_USER_ID, specialty="neuro", is_verified=True))
    db.flush()


def _create_patient(db, *, user_id: int, clinic_id: int) -> Patient:
    db.merge(User(id=user_id, role="patient", is_active=True, hashed_password="x"))
    db.flush()
    patient = Patient(user_id=user_id, clinic_id=clinic_id, enrollment_status="active")
    db.add(patient)
    db.flush()
    return patient


def _configure_overrides():
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_get_current_user_doctor
    app.dependency_overrides[get_current_clinic_id] = override_get_current_clinic_id


def _clear_overrides_and_schema():
    app.dependency_overrides.clear()
    drop_all_sqlite_safe(engine, Base)


def test_my_patients_returns_only_active_non_ended_assignments():
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()

    _seed_verified_doctor(db)
    included_patient = _create_patient(db, user_id=1001, clinic_id=CLINIC_ID)
    included_patient_id = included_patient.id
    ended_patient = _create_patient(db, user_id=1002, clinic_id=CLINIC_ID)
    inactive_patient = _create_patient(db, user_id=1003, clinic_id=CLINIC_ID)
    other_clinic_patient = _create_patient(db, user_id=1004, clinic_id=OTHER_CLINIC_ID)

    db.add(
        DoctorPatient(
            clinic_id=CLINIC_ID,
            patient_id=included_patient.id,
            doctor_id=DOCTOR_USER_ID,
            role="primary",
            status="active",
            episode_ended_at=None,
        )
    )
    db.add(
        DoctorPatient(
            clinic_id=CLINIC_ID,
            patient_id=ended_patient.id,
            doctor_id=DOCTOR_USER_ID,
            role="primary",
            status="active",
            episode_ended_at=datetime.now(timezone.utc),
        )
    )
    db.add(
        DoctorPatient(
            clinic_id=CLINIC_ID,
            patient_id=inactive_patient.id,
            doctor_id=DOCTOR_USER_ID,
            role="primary",
            status="inactive",
            episode_ended_at=None,
        )
    )
    db.add(
        DoctorPatient(
            clinic_id=OTHER_CLINIC_ID,
            patient_id=other_clinic_patient.id,
            doctor_id=DOCTOR_USER_ID,
            role="primary",
            status="active",
            episode_ended_at=None,
        )
    )
    db.commit()
    db.close()

    _configure_overrides()
    client = TestClient(app)
    response = client.get("/api/doctor-patient/my")

    _clear_overrides_and_schema()

    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    assert body[0]["patient_id"] == included_patient_id


def test_my_patients_deduplicates_and_uses_assigned_at():
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    # Simulate LEGACY pre-index data: the partial unique index now prevents
    # duplicate-live rows, but /my keeps a defensive dedup for any that predate
    # it. Drop the index so this test can seed the duplicates it verifies.
    db.execute(text("DROP INDEX IF EXISTS ux_doctor_patient_one_live_per_pair"))
    db.commit()

    _seed_verified_doctor(db)
    duplicate_patient = _create_patient(db, user_id=1101, clinic_id=CLINIC_ID)
    duplicate_patient_id = duplicate_patient.id

    newest_assigned_at = datetime(2026, 4, 10, 10, 0, tzinfo=timezone.utc)
    older_assigned_at = datetime(2026, 4, 9, 10, 0, tzinfo=timezone.utc)

    db.add(
        DoctorPatient(
            clinic_id=CLINIC_ID,
            patient_id=duplicate_patient.id,
            doctor_id=DOCTOR_USER_ID,
            role="primary",
            status="active",
            assigned_at=newest_assigned_at,
            created_at=datetime(2026, 4, 12, 9, 0, tzinfo=timezone.utc),
            episode_ended_at=None,
        )
    )
    db.add(
        DoctorPatient(
            clinic_id=CLINIC_ID,
            patient_id=duplicate_patient.id,
            doctor_id=DOCTOR_USER_ID,
            role="consultant",
            status="active",
            assigned_at=older_assigned_at,
            created_at=datetime(2026, 4, 8, 9, 0, tzinfo=timezone.utc),
            episode_ended_at=None,
        )
    )
    db.commit()
    db.close()

    _configure_overrides()
    client = TestClient(app)
    response = client.get("/api/doctor-patient/my")

    _clear_overrides_and_schema()

    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    assert body[0]["patient_id"] == duplicate_patient_id
    assert body[0]["assigned_at"].startswith("2026-04-10T10:00:00")

