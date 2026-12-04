from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_clinic_id, get_current_user
from app.api.endpoints.patients import router as patients_router
from app.db.database import Base, get_db
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_patient import DoctorPatient
from app.models.patient import Patient
from app.models.user import User
from tests.conftest_sqlite_helper import create_all_sqlite_safe, drop_all_sqlite_safe

TEST_DATABASE_URL = "sqlite://"
engine = create_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

app = FastAPI()
app.include_router(patients_router, prefix="/api/patients")

CLINIC_ID = 1
PATIENT_USER_ID = 1001
DOCTOR_USER_ID = 2001
OTHER_DOCTOR_USER_ID = 2002
ADMIN_USER_ID = 3001


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


def override_get_current_clinic_id():
    return CLINIC_ID


def override_get_current_user_patient():
    return SimpleNamespace(id=PATIENT_USER_ID, role="patient", is_active=True)


def override_get_current_user_doctor():
    return SimpleNamespace(id=DOCTOR_USER_ID, role="doctor", is_active=True)


def _seed_base_data(db):
    db.merge(Clinic(id=CLINIC_ID, name="Default Clinic", slug="default", is_active=True))
    db.merge(User(id=PATIENT_USER_ID, role="patient", is_active=True, hashed_password="x"))
    db.merge(User(id=DOCTOR_USER_ID, role="doctor", is_active=True, full_name="Dr. One", hashed_password="x"))
    db.merge(User(id=OTHER_DOCTOR_USER_ID, role="doctor", is_active=True, full_name="Dr. Two", hashed_password="x"))
    db.merge(User(id=ADMIN_USER_ID, role="admin", is_active=True, full_name="Admin User", hashed_password="x"))
    db.merge(Doctor(user_id=DOCTOR_USER_ID, specialty="neuro", is_verified=True))
    db.merge(Doctor(user_id=OTHER_DOCTOR_USER_ID, specialty="msk", is_verified=False))
    db.flush()

    patient = Patient(user_id=PATIENT_USER_ID, clinic_id=CLINIC_ID, enrollment_status="active")
    db.add(patient)
    db.flush()

    db.add(
        DoctorPatient(
            clinic_id=CLINIC_ID,
            patient_id=patient.id,
            doctor_id=DOCTOR_USER_ID,
            role="primary",
            status="active",
        )
    )
    db.add(
        DoctorPatient(
            clinic_id=CLINIC_ID,
            patient_id=patient.id,
            doctor_id=OTHER_DOCTOR_USER_ID,
            role="consult",
            status="completed",
        )
    )
    db.add(
        DoctorPatient(
            clinic_id=CLINIC_ID,
            patient_id=patient.id,
            doctor_id=ADMIN_USER_ID,
            role="primary",
            status="active",
        )
    )
    db.commit()


def test_me_doctors_returns_active_assignments_only():
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    _seed_base_data(db)
    db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_get_current_user_patient
    app.dependency_overrides[get_current_clinic_id] = override_get_current_clinic_id

    client = TestClient(app)
    response = client.get("/api/patients/me/doctors")

    app.dependency_overrides.clear()
    drop_all_sqlite_safe(engine, Base)

    assert response.status_code == 200
    body = response.json()
    assert body["patient_id"] > 0
    assert len(body["doctors"]) == 1
    assert body["doctors"][0]["doctor_user_id"] == DOCTOR_USER_ID
    assert body["doctors"][0]["specialty"] == "neuro"
    assert body["doctors"][0]["assignment_role"] == "primary"
    assert all(item["doctor_user_id"] != ADMIN_USER_ID for item in body["doctors"])


def test_me_doctors_forbidden_for_non_patient_role():
    create_all_sqlite_safe(engine, Base)

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_get_current_user_doctor
    app.dependency_overrides[get_current_clinic_id] = override_get_current_clinic_id

    client = TestClient(app)
    response = client.get("/api/patients/me/doctors")

    app.dependency_overrides.clear()
    drop_all_sqlite_safe(engine, Base)

    assert response.status_code == 403


def test_me_doctors_returns_404_when_patient_profile_missing():
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    db.merge(Clinic(id=CLINIC_ID, name="Default Clinic", slug="default", is_active=True))
    db.merge(User(id=PATIENT_USER_ID, role="patient", is_active=True, hashed_password="x"))
    db.commit()
    db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_get_current_user_patient
    app.dependency_overrides[get_current_clinic_id] = override_get_current_clinic_id

    client = TestClient(app)
    response = client.get("/api/patients/me/doctors")

    app.dependency_overrides.clear()
    drop_all_sqlite_safe(engine, Base)

    assert response.status_code == 404

