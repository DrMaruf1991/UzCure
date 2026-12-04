"""Integration tests for checkin endpoints."""
from app.core.clinic_time import clinic_today
from types import SimpleNamespace

import pytest
from app.api.deps import get_current_user, get_current_clinic_id
from app.db.database import Base, get_db
from app.main import app
from app.models.daily_log import DailyLog
from app.models.patient import Patient
from app.models.user import User
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from tests.conftest_sqlite_helper import create_all_sqlite_safe, drop_all_sqlite_safe

TEST_DATABASE_URL = "sqlite://"
engine = create_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

CLINIC_ID = 1
PATIENT_USER_ID = 501
DOCTOR_USER_ID = 502
ADMIN_USER_ID = 503


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


def override_get_current_user_patient():
    return SimpleNamespace(id=PATIENT_USER_ID, role="patient", is_active=True, phone="+998900000001",
                           full_name="Test Patient")


def override_get_current_user_doctor():
    return SimpleNamespace(id=DOCTOR_USER_ID, role="doctor", is_active=True, phone="+998900000002",
                           full_name="Test Doctor")


def override_get_current_user_admin():
    return SimpleNamespace(id=ADMIN_USER_ID, role="admin", is_active=True, phone="+998900000003",
                           full_name="Test Admin")


def override_get_current_clinic_id():
    return CLINIC_ID


@pytest.fixture(scope="module", autouse=True)
def setup_db():
    create_all_sqlite_safe(engine, Base)
    yield
    drop_all_sqlite_safe(engine, Base)


@pytest.fixture()
def db_session():
    db = TestingSessionLocal()
    yield db
    db.rollback()
    db.close()


@pytest.fixture()
def client(db_session):
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_get_current_user_patient
    app.dependency_overrides[get_current_clinic_id] = override_get_current_clinic_id
    yield TestClient(app)
    app.dependency_overrides.pop(get_current_user, None)
    app.dependency_overrides.pop(get_current_clinic_id, None)
    app.dependency_overrides.pop(get_db, None)


@pytest.fixture()
def client_doctor(db_session):
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_get_current_user_doctor
    app.dependency_overrides[get_current_clinic_id] = override_get_current_clinic_id
    yield TestClient(app)
    app.dependency_overrides.pop(get_current_user, None)
    app.dependency_overrides.pop(get_current_clinic_id, None)
    app.dependency_overrides.pop(get_db, None)


@pytest.fixture()
def client_admin(db_session):
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_get_current_user_admin
    app.dependency_overrides[get_current_clinic_id] = override_get_current_clinic_id
    yield TestClient(app)
    app.dependency_overrides.pop(get_current_user, None)
    app.dependency_overrides.pop(get_current_clinic_id, None)
    app.dependency_overrides.pop(get_db, None)


@pytest.fixture()
def patient_user(db_session):
    db_session.merge(User(
        id=PATIENT_USER_ID,
        phone="+998900000001",
        hashed_password="hashed",
        role="patient",
        full_name="Test Patient",
        is_active=True,
        phone_verified=True,
    ))
    db_session.commit()
    patient = db_session.merge(Patient(id=PATIENT_USER_ID, user_id=PATIENT_USER_ID, clinic_id=CLINIC_ID))
    db_session.commit()
    db_session.refresh(patient)
    return patient


@pytest.fixture()
def doctor_user(db_session):
    user = db_session.merge(User(
        id=DOCTOR_USER_ID,
        phone="+998900000002",
        hashed_password="hashed",
        role="doctor",
        full_name="Test Doctor",
        is_active=True,
        phone_verified=True,
    ))
    db_session.commit()
    return user


# =============================================================================
# GET /api/checkin/today
# =============================================================================

def test_get_today_no_patient(client):
    """No patient record → has_checked_in=False, streak=0."""
    response = client.get("/api/checkin/today")
    assert response.status_code == 200
    data = response.json()
    assert data["has_checked_in"] is False
    assert data["streak"] == 0


def test_get_today_patient_no_log(client, patient_user, db_session):
    """Patient exists but no log today → has_checked_in=False."""
    # Remove any existing logs for today
    db_session.query(DailyLog).filter(
        DailyLog.patient_id == patient_user.id,
        DailyLog.log_date == clinic_today()
    ).delete()
    db_session.commit()

    response = client.get("/api/checkin/today")
    assert response.status_code == 200
    data = response.json()
    assert data["has_checked_in"] is False
    assert data["streak"] == 0


def test_get_today_patient_with_log(client, patient_user, db_session):
    """Patient has log today → has_checked_in=True, streak>=1."""
    log = DailyLog(
        patient_id=patient_user.id,
        log_date=clinic_today(),
        pain_score=3,
        fatigue_level="low",
        mood_score=6,
    )
    db_session.add(log)
    db_session.commit()

    response = client.get("/api/checkin/today")
    assert response.status_code == 200
    data = response.json()
    assert data["has_checked_in"] is True
    assert data["streak"] >= 1

    db_session.delete(log)
    db_session.commit()


# =============================================================================
# GET /api/checkin/history
# =============================================================================

def test_get_history_no_patient(client):
    """No patient → empty list."""
    response = client.get("/api/checkin/history")
    assert response.status_code == 200
    assert response.json() == []


def test_get_history_with_logs(client, patient_user, db_session):
    """Patient with logs → returns list."""
    log = DailyLog(
        patient_id=patient_user.id,
        log_date=clinic_today(),
        pain_score=4,
    )
    db_session.add(log)
    db_session.commit()

    response = client.get("/api/checkin/history?days=30")
    assert response.status_code == 200
    data = response.json()
    assert isinstance(data, list)
    assert len(data) >= 1
    assert "pain_score" in data[0]

    db_session.delete(log)
    db_session.commit()


def test_get_history_default_days(client, patient_user, db_session):
    """Default 30 days history."""
    response = client.get("/api/checkin/history")
    assert response.status_code == 200
    assert isinstance(response.json(), list)


# =============================================================================
# GET /api/checkin/pending
# =============================================================================

def test_get_pending_patient_role_forbidden(client):
    """Patient role → 403."""
    response = client.get("/api/checkin/pending")
    assert response.status_code == 403


def test_get_pending_admin_role(client_admin, db_session):
    """Admin role → 403. Pinned 200 until 2026-09-29: a flagged check-in (pain,
    the "something wrong" text) is clinical content, and system administration
    is not clinical access (app/api/deps/patient_access.py)."""
    response = client_admin.get("/api/checkin/pending")
    assert response.status_code == 403


def test_get_pending_doctor_role(client_doctor, db_session):
    """Doctor role → 200, only their patients."""
    response = client_doctor.get("/api/checkin/pending")
    assert response.status_code == 200
    assert isinstance(response.json(), list)


def test_get_pending_contains_flagged_logs(client_doctor, doctor_user, patient_user, db_session):
    """Flagged logs (something_wrong=True) appear in the assigned doctor's pending
    list. (Ran as the admin until 2026-09-29; the admin is refused now.)"""
    from app.models.doctor_patient import DoctorPatient

    if not db_session.query(DoctorPatient).filter_by(
        doctor_id=DOCTOR_USER_ID, patient_id=patient_user.id, clinic_id=CLINIC_ID
    ).first():
        db_session.add(DoctorPatient(doctor_id=DOCTOR_USER_ID, patient_id=patient_user.id,
                                     clinic_id=CLINIC_ID, status="active"))
        db_session.commit()
    log = DailyLog(
        patient_id=patient_user.id,
        log_date=clinic_today(),
        pain_score=5,
        something_wrong=True,
        something_wrong_description="Severe pain",
    )
    db_session.add(log)
    db_session.commit()

    response = client_doctor.get("/api/checkin/pending")
    assert response.status_code == 200
    data = response.json()
    flagged = [item for item in data if item.get("something_wrong") is True]
    assert len(flagged) >= 1

    db_session.delete(log)
    db_session.commit()


# =============================================================================
# POST /api/checkin/daily — submit_checkin
# =============================================================================

def test_submit_checkin_no_patient(db_session):
    """No patient record → 404."""
    # Clean up any existing patients for this test
    db_session.query(Patient).filter(Patient.user_id == PATIENT_USER_ID).delete()
    db_session.commit()
    
    # Create fresh client after cleanup
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_get_current_user_patient
    app.dependency_overrides[get_current_clinic_id] = override_get_current_clinic_id
    client = TestClient(app)
    
    response = client.post("/api/checkin/daily", json={"pain_score": 3})
    assert response.status_code == 404
    
    app.dependency_overrides.pop(get_current_user, None)
    app.dependency_overrides.pop(get_current_clinic_id, None)
    app.dependency_overrides.pop(get_db, None)


def test_submit_checkin_success(client, patient_user, db_session):
    """Patient submits checkin → 200, response has id and log_date."""
    # Remove existing log
    db_session.query(DailyLog).filter(
        DailyLog.patient_id == patient_user.id,
        DailyLog.log_date == clinic_today()
    ).delete()
    db_session.commit()

    response = client.post("/api/checkin/daily", json={
        "pain_score": 3,
        "fatigue_level": "low",
        "has_swelling": False,
        "felt_safe": True,
        "mood_score": 7,
    })
    assert response.status_code == 200
    data = response.json()
    assert "id" in data
    assert "log_date" in data
    assert data["pain_score"] == 3
    saved_log = (
        db_session.query(DailyLog)
        .filter(DailyLog.patient_id == patient_user.id)
        .one()
    )
    assert saved_log.pain_baseline is None

    # Cleanup
    db_session.query(DailyLog).filter(DailyLog.patient_id == patient_user.id).delete()
    db_session.commit()


def test_submit_checkin_idempotent(client, patient_user, db_session):
    """Submitting twice today updates existing log."""
    db_session.query(DailyLog).filter(
        DailyLog.patient_id == patient_user.id,
        DailyLog.log_date == clinic_today()
    ).delete()
    db_session.commit()

    client.post("/api/checkin/daily", json={"pain_score": 3})
    response = client.post("/api/checkin/daily", json={"pain_score": 5})

    assert response.status_code == 200
    data = response.json()
    assert data["pain_score"] == 5

    db_session.query(DailyLog).filter(DailyLog.patient_id == patient_user.id).delete()
    db_session.commit()
