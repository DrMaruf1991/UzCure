"""S5: registering a patient never renames or silently takes over an existing account.

Before the fix POST /api/patients found the account by phone, overwrote its name and
phone with the form's, reactivated the enrollment and assigned the caller, whatever
state the enrollment was in.
"""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_clinic_id, get_current_user
from app.api.endpoints.patients import router as patients_router
from app.core.exception_handler import register_exception_handlers
from app.db.database import Base, get_db
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.doctor_patient import DoctorPatient
from app.models.patient import Patient
from app.models.user import User
from tests.conftest_sqlite_helper import create_all_sqlite_safe, drop_all_sqlite_safe

engine = create_engine(
    "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
app = FastAPI()
app.include_router(patients_router, prefix="/api/patients")
register_exception_handlers(app)

CLINIC_ID = 21
OTHER_CLINIC_ID = 22
DOCTOR_USER_ID = 901
OTHER_DOCTOR_USER_ID = 902
PHONE = "+998901234321"


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture
def client():
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    for clinic_id in (CLINIC_ID, OTHER_CLINIC_ID):
        db.merge(Clinic(id=clinic_id, name=f"Clinic {clinic_id}", slug=f"c{clinic_id}", is_active=True))
    for doctor_id in (DOCTOR_USER_ID, OTHER_DOCTOR_USER_ID):
        db.merge(User(id=doctor_id, role="doctor", is_active=True, hashed_password="x"))
        db.merge(Doctor(user_id=doctor_id, is_verified=True))
    db.flush()
    for doctor_id, clinic_id in (
        (DOCTOR_USER_ID, CLINIC_ID),
        (OTHER_DOCTOR_USER_ID, CLINIC_ID),
        (OTHER_DOCTOR_USER_ID, OTHER_CLINIC_ID),
    ):
        db.add(DoctorClinicMembership(doctor_user_id=doctor_id, clinic_id=clinic_id, status="active"))
    db.commit()
    db.close()
    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app)
    app.dependency_overrides.clear()
    drop_all_sqlite_safe(engine, Base)


def register(client, full_name, *, doctor_id=DOCTOR_USER_ID, clinic_id=CLINIC_ID):
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=doctor_id, role="doctor", is_active=True
    )
    app.dependency_overrides[get_current_clinic_id] = lambda: clinic_id
    return client.post("/api/patients", json={"full_name": full_name, "phone": PHONE})


def _account(body):
    db = TestingSessionLocal()
    try:
        return db.query(User).filter(User.id == body["user_id"]).one().full_name
    finally:
        db.close()


def test_existing_active_patient_is_refused_and_not_renamed(client):
    first = register(client, "Original Name").json()

    response = register(client, "Other Name", doctor_id=OTHER_DOCTOR_USER_ID)

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "PATIENT_ALREADY_REGISTERED"
    assert _account(first) == "Original Name"
    db = TestingSessionLocal()
    assert db.query(DoctorPatient).filter(DoctorPatient.doctor_id == OTHER_DOCTOR_USER_ID).count() == 0
    db.close()


def test_discharged_patient_is_readmitted_without_rename(client):
    first = register(client, "Original Name").json()
    db = TestingSessionLocal()
    db.query(Patient).filter(Patient.id == first["patient_id"]).update(
        {"enrollment_status": "discharged"}
    )
    db.commit()
    db.close()

    response = register(client, "Other Name", doctor_id=OTHER_DOCTOR_USER_ID)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["patient_id"] == first["patient_id"]
    assert body["assigned_doctor_id"] == OTHER_DOCTOR_USER_ID
    db = TestingSessionLocal()
    assert db.query(Patient).filter(Patient.id == body["patient_id"]).one().enrollment_status == "active"
    db.close()
    assert _account(body) == "Original Name"


def test_existing_account_from_another_clinic_is_enrolled_without_rename(client):
    register(client, "Original Name")

    response = register(client, "Other Name", doctor_id=OTHER_DOCTOR_USER_ID, clinic_id=OTHER_CLINIC_ID)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created_new_user"] is False
    assert body["created_new_enrollment"] is True
    assert _account(body) == "Original Name"


def test_new_phone_creates_patient(client):
    response = register(client, "New Person")

    assert response.status_code == 200, response.text
    assert response.json()["created_new_user"] is True
    assert _account(response.json()) == "New Person"


@pytest.fixture
def sms(monkeypatch):
    from app.api.endpoints import patients as patients_module

    sent = []
    monkeypatch.setattr(patients_module, "enqueue_sms", lambda db, **kw: sent.append(kw))
    return sent


def test_own_doctor_resends_the_setup_sms_to_a_pending_patient(client, sms):
    first = register(client, "Original Name").json()
    sms.clear()

    response = register(client, "Other Name")

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "PATIENT_ALREADY_REGISTERED"
    assert [s["template_name"] for s in sms] == ["account_setup_link"]
    assert _account(first) == "Original Name"
    db = TestingSessionLocal()
    assert db.query(DoctorPatient).filter(DoctorPatient.patient_id == first["patient_id"]).count() == 1
    db.close()


def test_unassigned_doctor_gets_no_setup_sms(client, sms):
    register(client, "Original Name")
    sms.clear()

    response = register(client, "Other Name", doctor_id=OTHER_DOCTOR_USER_ID)

    assert response.status_code == 409, response.text
    assert sms == []
