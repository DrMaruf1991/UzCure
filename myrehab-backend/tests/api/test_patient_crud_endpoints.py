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
from app.models.doctor_clinic_membership import DoctorClinicMembership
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

CLINIC_ID = 12
DOCTOR_USER_ID = 801
OTHER_DOCTOR_USER_ID = 802
ADMIN_USER_ID = 803
PATIENT_USER_ID = 804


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


def override_get_current_user_admin():
    return SimpleNamespace(id=ADMIN_USER_ID, role="admin", is_active=True)


def _seed_base_data(db):
    db.merge(Clinic(id=CLINIC_ID, name="CRUD Clinic", slug="crud-clinic", is_active=True))
    db.merge(User(id=DOCTOR_USER_ID, role="doctor", is_active=True, hashed_password="x"))
    db.merge(User(id=OTHER_DOCTOR_USER_ID, role="doctor", is_active=True, hashed_password="x"))
    db.merge(User(id=ADMIN_USER_ID, role="admin", is_active=True, hashed_password="x"))
    db.merge(User(id=PATIENT_USER_ID, role="patient", is_active=True, hashed_password="x"))
    db.merge(Doctor(user_id=DOCTOR_USER_ID, is_verified=True))
    db.merge(Doctor(user_id=OTHER_DOCTOR_USER_ID, is_verified=True))
    db.merge(
        DoctorClinicMembership(
            doctor_user_id=DOCTOR_USER_ID,
            clinic_id=CLINIC_ID,
            status="active",
            is_primary_membership=True,
        )
    )
    db.merge(
        DoctorClinicMembership(
            doctor_user_id=OTHER_DOCTOR_USER_ID,
            clinic_id=CLINIC_ID,
            status="active",
            is_primary_membership=False,
        )
    )
    db.flush()

    patient = Patient(
        user_id=PATIENT_USER_ID,
        clinic_id=CLINIC_ID,
        enrollment_status="active",
        diagnosis="Old Dx",
    )
    db.add(patient)
    db.flush()

    db.add(
        DoctorPatient(
            doctor_id=DOCTOR_USER_ID,
            patient_id=patient.id,
            clinic_id=CLINIC_ID,
            status="active",
            role="primary",
        )
    )
    db.commit()
    return patient.id


def test_patient_put_updates_full_profile_for_assigned_doctor():
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    patient_id = _seed_base_data(db)
    db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_get_current_user_doctor
    app.dependency_overrides[get_current_clinic_id] = override_get_current_clinic_id

    client = TestClient(app)
    response = client.put(
        f"/api/patients/{patient_id}",
        json={"name": "Updated Name", "phone": "+998909990000", "diagnosis": "New Dx"},
    )

    app.dependency_overrides.clear()
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Updated Name"
    assert body["diagnosis"] == "New Dx"

    db = TestingSessionLocal()
    patient = db.query(Patient).filter(Patient.id == patient_id).first()
    user = db.query(User).filter(User.id == PATIENT_USER_ID).first() if patient else None
    db.close()
    drop_all_sqlite_safe(engine, Base)
    assert patient is not None
    assert user is not None
    assert user.full_name == "Updated Name"


def test_patient_patch_updates_partial_fields():
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    patient_id = _seed_base_data(db)
    db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_get_current_user_doctor
    app.dependency_overrides[get_current_clinic_id] = override_get_current_clinic_id

    client = TestClient(app)
    response = client.patch(
        f"/api/patients/{patient_id}",
        json={"diagnosis": "Patch Dx"},
    )

    app.dependency_overrides.clear()
    assert response.status_code == 200
    body = response.json()
    assert body["diagnosis"] == "Patch Dx"

    db = TestingSessionLocal()
    patient = db.query(Patient).filter(Patient.id == patient_id).first()
    db.close()
    drop_all_sqlite_safe(engine, Base)
    assert patient is not None
    assert patient.diagnosis == "Patch Dx"


def test_patient_delete_soft_deletes_and_keeps_row():
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    patient_id = _seed_base_data(db)
    db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_get_current_user_doctor
    app.dependency_overrides[get_current_clinic_id] = override_get_current_clinic_id

    client = TestClient(app)
    response = client.delete(f"/api/patients/{patient_id}")

    app.dependency_overrides.clear()
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "deleted"
    assert body["soft_deleted"] is True

    db = TestingSessionLocal()
    patient = db.query(Patient).filter(Patient.id == patient_id).first()
    user = db.query(User).filter(User.id == PATIENT_USER_ID).first()
    assignment = db.query(DoctorPatient).filter(DoctorPatient.patient_id == patient_id).first()
    db.close()
    drop_all_sqlite_safe(engine, Base)

    assert patient is not None
    assert patient.enrollment_status == "discharged"
    assert patient.discharged_at is not None
    assert assignment is not None
    assert assignment.status == "completed"
    assert user is not None
    assert user.is_active is False


def test_patient_patch_forbidden_for_unassigned_doctor():
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    patient_id = _seed_base_data(db)
    db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=OTHER_DOCTOR_USER_ID, role="doctor", is_active=True)
    app.dependency_overrides[get_current_clinic_id] = override_get_current_clinic_id

    client = TestClient(app)
    response = client.patch(
        f"/api/patients/{patient_id}",
        json={"diagnosis": "Should fail"},
    )

    app.dependency_overrides.clear()
    drop_all_sqlite_safe(engine, Base)
    assert response.status_code == 403


def test_patient_delete_refused_for_admin_without_assignment():
    """Pinned 200 until 2026-09-29. DELETE /api/patients/{id} is the treating
    doctor's route; the system admin discharges an enrollment through
    DELETE /api/admin/patients/{id} and is refused here (patient_access.py)."""
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    patient_id = _seed_base_data(db)
    db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_get_current_user_admin
    app.dependency_overrides[get_current_clinic_id] = override_get_current_clinic_id

    client = TestClient(app)
    response = client.delete(f"/api/patients/{patient_id}")

    app.dependency_overrides.clear()
    drop_all_sqlite_safe(engine, Base)
    assert response.status_code == 403

