"""Contract tests for admin clinic doctor/patient list endpoints + patient pagination fix.

Covers the hardening shipped with the admin clinics audit:

  - GET /api/admin/clinics/{id}/doctors returns membership + doctor
    profile + user data, paginated, with correct total.
  - GET /api/admin/clinics/{id}/patients returns enrolled patients,
    paginated, with correct total; respects status / include_inactive.
  - Global GET /api/admin/patients now returns full total (not page size)
    and explicit status filter wins over include_inactive.
  - GET /api/admin/clinics/{id}/stats clamps *_remaining to >= 0.
"""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_clinic_id, get_current_user
from app.db.database import get_db
from app.main import app
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.doctor_patient import DoctorPatient
from app.models.doctor_patient_assignment_event import DoctorPatientAssignmentEvent
from app.models.doctor_review import DoctorReview
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.rehab_plan import RehabPlan
from app.models.user import User
from tests.fixture_schema import create_tables, drop_tables


TEST_DATABASE_URL = "sqlite://"
engine = create_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

TABLES = [
    Clinic.__table__,
    User.__table__,
    Doctor.__table__,
    DoctorReview.__table__,
    Patient.__table__,
    DoctorPatient.__table__,
    DoctorPatientAssignmentEvent.__table__,
    DoctorClinicMembership.__table__,
    PatientEnrollmentEvent.__table__,
    RehabPlan.__table__,
]


@pytest.fixture
def db_session():
    create_tables(engine, TABLES)
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()
        drop_tables(engine, TABLES)


@pytest.fixture
def client(db_session):
    state = {"user": None, "clinic_id": 1}

    def override_get_db():
        yield db_session

    def override_get_current_clinic_id():
        return int(state["clinic_id"] or 1)

    def override_get_current_user():
        if state["user"] is None:
            raise HTTPException(status_code=401, detail="Unauthorized")
        return state["user"]

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_clinic_id] = override_get_current_clinic_id
    app.dependency_overrides[get_current_user] = override_get_current_user

    with TestClient(app) as test_client:
        def auth_as(user: User, *, clinic_id: int = 1):
            state["user"] = SimpleNamespace(
                id=user.id,
                role=user.role,
                is_active=True,
                full_name=user.full_name,
            )
            state["clinic_id"] = clinic_id
        yield test_client, auth_as

    app.dependency_overrides.clear()


def _seed_admin(db_session):
    admin = User(role="admin", is_active=True)
    db_session.add(admin)
    db_session.commit()
    db_session.refresh(admin)
    return admin


def _seed_clinic(db_session, name="Test Clinic", slug="test-clinic"):
    clinic = Clinic(name=name, slug=slug, city="Tashkent", is_active=True,
                    max_patients=500, max_doctors=50)
    db_session.add(clinic)
    db_session.commit()
    db_session.refresh(clinic)
    return clinic


def _seed_doctor(db_session, clinic_id, *, specialty="Cardio", membership_status="active"):
    user = User(role="doctor", is_active=True)
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    db_session.add(Doctor(user_id=user.id, is_verified=True, specialty=specialty))
    db_session.add(DoctorClinicMembership(
        doctor_user_id=user.id,
        clinic_id=clinic_id,
        status=membership_status,
    ))
    db_session.commit()
    return user


def _seed_patient(db_session, clinic_id, *, enrollment_status="active"):
    user = User(role="patient", is_active=True)
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    patient = Patient(
        clinic_id=clinic_id,
        user_id=user.id,
        enrollment_status=enrollment_status,
    )
    db_session.add(patient)
    db_session.commit()
    db_session.refresh(patient)
    return patient


# =============================================================================
# GET /api/admin/clinics/{id}/doctors
# =============================================================================

def test_list_clinic_doctors_returns_active_memberships(client, db_session):
    test_client, auth_as = client
    admin = _seed_admin(db_session)
    clinic = _seed_clinic(db_session)
    _seed_doctor(db_session, clinic.id)
    _seed_doctor(db_session, clinic.id)
    _seed_doctor(db_session, clinic.id, membership_status="left")

    auth_as(admin, clinic_id=clinic.id)
    res = test_client.get(f"/api/admin/clinics/{clinic.id}/doctors")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["total"] == 2  # 'left' excluded by default
    assert len(body["doctors"]) == 2
    for item in body["doctors"]:
        assert item["membership_status"] == "active"
        assert item["specialty"] == "Cardio"
        assert "doctor_user_id" in item
        assert "membership_id" in item


def test_list_clinic_doctors_include_inactive(client, db_session):
    test_client, auth_as = client
    admin = _seed_admin(db_session)
    clinic = _seed_clinic(db_session)
    _seed_doctor(db_session, clinic.id)
    _seed_doctor(db_session, clinic.id, membership_status="left")

    auth_as(admin, clinic_id=clinic.id)
    res = test_client.get(f"/api/admin/clinics/{clinic.id}/doctors?include_inactive=true")
    assert res.status_code == 200
    body = res.json()
    assert body["total"] == 2


def test_list_clinic_doctors_pagination(client, db_session):
    test_client, auth_as = client
    admin = _seed_admin(db_session)
    clinic = _seed_clinic(db_session)
    for i in range(5):
        _seed_doctor(db_session, clinic.id)

    auth_as(admin, clinic_id=clinic.id)
    res = test_client.get(f"/api/admin/clinics/{clinic.id}/doctors?limit=2&page=1")
    body = res.json()
    assert body["total"] == 5
    assert len(body["doctors"]) == 2
    assert body["page"] == 1
    assert body["limit"] == 2


def test_list_clinic_doctors_404_on_missing_clinic(client, db_session):
    test_client, auth_as = client
    admin = _seed_admin(db_session)
    auth_as(admin, clinic_id=1)
    res = test_client.get("/api/admin/clinics/99999/doctors")
    assert res.status_code == 404


# =============================================================================
# GET /api/admin/clinics/{id}/patients
# =============================================================================

def test_list_clinic_patients_defaults_to_active(client, db_session):
    test_client, auth_as = client
    admin = _seed_admin(db_session)
    clinic = _seed_clinic(db_session)
    _seed_patient(db_session, clinic.id)
    _seed_patient(db_session, clinic.id, enrollment_status="discharged")

    auth_as(admin, clinic_id=clinic.id)
    res = test_client.get(f"/api/admin/clinics/{clinic.id}/patients")
    assert res.status_code == 200
    body = res.json()
    assert body["total"] == 1
    assert body["patients"][0]["enrollment_status"] == "active"


def test_list_clinic_patients_explicit_discharged_status(client, db_session):
    """Explicit status filter must NOT be silently overridden."""
    test_client, auth_as = client
    admin = _seed_admin(db_session)
    clinic = _seed_clinic(db_session)
    _seed_patient(db_session, clinic.id)
    _seed_patient(db_session, clinic.id, enrollment_status="discharged")

    auth_as(admin, clinic_id=clinic.id)
    res = test_client.get(f"/api/admin/clinics/{clinic.id}/patients?status=discharged")
    body = res.json()
    assert body["total"] == 1
    assert body["patients"][0]["enrollment_status"] == "discharged"


def test_list_clinic_patients_include_inactive_shows_all(client, db_session):
    test_client, auth_as = client
    admin = _seed_admin(db_session)
    clinic = _seed_clinic(db_session)
    _seed_patient(db_session, clinic.id)
    _seed_patient(db_session, clinic.id, enrollment_status="paused")
    _seed_patient(db_session, clinic.id, enrollment_status="discharged")

    auth_as(admin, clinic_id=clinic.id)
    res = test_client.get(f"/api/admin/clinics/{clinic.id}/patients?include_inactive=true")
    body = res.json()
    assert body["total"] == 3


def test_list_clinic_patients_rejects_invalid_status(client, db_session):
    test_client, auth_as = client
    admin = _seed_admin(db_session)
    clinic = _seed_clinic(db_session)
    auth_as(admin, clinic_id=clinic.id)
    res = test_client.get(f"/api/admin/clinics/{clinic.id}/patients?status=alien")
    assert res.status_code == 400


def test_list_clinic_patients_total_reflects_full_count_not_page(client, db_session):
    test_client, auth_as = client
    admin = _seed_admin(db_session)
    clinic = _seed_clinic(db_session)
    for i in range(7):
        _seed_patient(db_session, clinic.id)

    auth_as(admin, clinic_id=clinic.id)
    res = test_client.get(f"/api/admin/clinics/{clinic.id}/patients?limit=3")
    body = res.json()
    assert body["total"] == 7
    assert len(body["patients"]) == 3


# =============================================================================
# GET /api/admin/patients — bug fixes
# =============================================================================

def test_global_admin_patients_total_is_real_count(client, db_session):
    test_client, auth_as = client
    admin = _seed_admin(db_session)
    clinic = _seed_clinic(db_session)
    for i in range(8):
        _seed_patient(db_session, clinic.id)

    auth_as(admin, clinic_id=clinic.id)
    res = test_client.get(f"/api/admin/patients?clinic_id={clinic.id}&limit=3")
    body = res.json()
    assert body["total"] == 8  # previously returned 3 (the page size)
    assert len(body["patients"]) == 3


def test_global_admin_patients_status_filter_wins_over_include_inactive(client, db_session):
    """Explicit ?status=discharged used to return 0 because
    include_inactive=False re-filtered to 'active'. That's fixed now."""
    test_client, auth_as = client
    admin = _seed_admin(db_session)
    clinic = _seed_clinic(db_session)
    _seed_patient(db_session, clinic.id)
    _seed_patient(db_session, clinic.id, enrollment_status="discharged")

    auth_as(admin, clinic_id=clinic.id)
    res = test_client.get(f"/api/admin/patients?clinic_id={clinic.id}&status=discharged")
    body = res.json()
    assert body["total"] == 1
    assert body["patients"][0]["enrollment_status"] == "discharged"


# =============================================================================
# GET /api/admin/clinics/{id}/stats — clamp
# =============================================================================

def test_stats_clamps_negative_remaining(client, db_session):
    """Over-subscribed clinic must report remaining=0, not a negative."""
    test_client, auth_as = client
    admin = _seed_admin(db_session)
    clinic = Clinic(name="Tiny", slug="tiny", city="Tashkent",
                    is_active=True, max_patients=1, max_doctors=1)
    db_session.add(clinic)
    db_session.commit()
    db_session.refresh(clinic)

    # 3 patients + 3 doctors against limits of 1/1
    for i in range(3):
        _seed_patient(db_session, clinic.id)
        _seed_doctor(db_session, clinic.id)

    auth_as(admin, clinic_id=clinic.id)
    res = test_client.get(f"/api/admin/clinics/{clinic.id}/stats")
    assert res.status_code == 200
    limits = res.json()["stats"]["limits"]
    assert limits["doctors_remaining"] == 0
    assert limits["patients_remaining"] == 0
    assert limits["is_doctors_overbooked"] is True
    assert limits["is_patients_overbooked"] is True
