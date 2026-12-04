import pytest
from tests.fixture_schema import create_tables, drop_tables

"""Contract tests for the /api/inbox/summary aggregator.

Verifies role-aware unread counts for alerts + notifications. The endpoint
must not leak cross-clinic alerts to doctors, must count the patient's own
open alerts for patient callers, and must always scope notifications by
``user_id`` regardless of role.
"""
from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_clinic_id, get_current_user
from app.db.database import get_db
from app.main import app
from app.models.clinic import Clinic
from app.services import alert_compat as ac
from app.models.doctor import Doctor
from app.models.doctor_patient import DoctorPatient
from app.models.doctor_patient_assignment_event import DoctorPatientAssignmentEvent
from app.models.doctor_review import DoctorReview
from app.models.notification import Notification, NotificationPreference
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.user import User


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
    PatientEnrollmentEvent.__table__,
    NotificationPreference.__table__,
    Notification.__table__,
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
        def auth_as(user: User, *, clinic_id: int):
            state["user"] = SimpleNamespace(
                id=user.id,
                role=user.role,
                is_active=True,
                full_name=user.full_name,
            )
            state["clinic_id"] = clinic_id
        yield test_client, auth_as

    app.dependency_overrides.clear()


def _seed(db_session):
    clinic_a = Clinic(name="A", slug="a", city="Tashkent", is_active=True)
    clinic_b = Clinic(name="B", slug="b", city="Samarkand", is_active=True)
    db_session.add_all([clinic_a, clinic_b])
    db_session.commit()
    for c in (clinic_a, clinic_b):
        db_session.refresh(c)

    patient_user = User(role="patient", is_active=True)
    doctor_user = User(role="doctor", is_active=True)
    db_session.add_all([patient_user, doctor_user])
    db_session.commit()

    patient = Patient(clinic_id=clinic_a.id, user_id=patient_user.id, enrollment_status="active")
    db_session.add(patient)
    db_session.add(Doctor(user_id=doctor_user.id, is_verified=True))
    db_session.flush()

    db_session.add(
        DoctorPatient(
            clinic_id=clinic_a.id,
            patient_id=patient.id,
            doctor_id=doctor_user.id,
            status="active",
            role="specialist",
        )
    )
    db_session.commit()

    return {
        "clinic_a": clinic_a,
        "clinic_b": clinic_b,
        "patient_user": patient_user,
        "doctor_user": doctor_user,
        "patient": patient,
    }


def _make_alert(db_session, patient_id, *, acknowledged=False, resolved=False):
    # Phase 10: an alert is a Notification (reference_type="alert_legacy")
    # targeted at the patient's active doctor(s).
    a = ac.create_alert(
        db_session,
        patient_id=patient_id,
        type="pain",
        message="Pain spike",
        severity="high",
    )
    if acknowledged and a is not None:
        ac.acknowledge(a, a.user_id)
        db_session.commit()
    if resolved and a is not None:
        ac.resolve(a, a.user_id)
        db_session.commit()
    return a


def _make_notif(db_session, user_id, *, read=False):
    n = Notification(
        user_id=user_id,
        title="T",
        body="B",
        notification_type="system",
        priority="normal",
        status="read" if read else "pending",
        read_at=datetime.now(timezone.utc) if read else None,
    )
    db_session.add(n)
    db_session.commit()
    return n


def test_inbox_summary_for_doctor_counts_unacknowledged_alerts(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)

    # 2 open unacknowledged + 1 acknowledged (should not count) + 1 resolved (should not count).
    _make_alert(db_session, ctx["patient"].id)
    _make_alert(db_session, ctx["patient"].id)
    _make_alert(db_session, ctx["patient"].id, acknowledged=True)
    _make_alert(db_session, ctx["patient"].id, resolved=True)

    _make_notif(db_session, ctx["doctor_user"].id)
    _make_notif(db_session, ctx["doctor_user"].id)
    _make_notif(db_session, ctx["doctor_user"].id, read=True)

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)
    res = test_client.get("/api/inbox/summary")
    assert res.status_code == 200
    body = res.json()
    assert body["alerts"] == 2
    assert body["notifications"] == 2
    assert body["total"] == 4
    assert body["scope"]["role"] == "doctor"
    assert body["scope"]["clinic_id"] == ctx["clinic_a"].id


def test_inbox_summary_doctor_scoped_by_clinic(client, db_session):
    """Same doctor viewing under clinic B (no assignment there) must see 0 alerts."""
    test_client, auth_as = client
    ctx = _seed(db_session)
    _make_alert(db_session, ctx["patient"].id)

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_b"].id)
    res = test_client.get("/api/inbox/summary").json()
    assert res["alerts"] == 0


def test_inbox_summary_for_patient_counts_own_open_alerts(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    _make_alert(db_session, ctx["patient"].id)
    _make_alert(db_session, ctx["patient"].id, resolved=True)

    _make_notif(db_session, ctx["patient_user"].id)

    auth_as(ctx["patient_user"], clinic_id=ctx["clinic_a"].id)
    res = test_client.get("/api/inbox/summary").json()
    assert res["alerts"] == 1  # resolved excluded
    assert res["notifications"] == 1
    assert res["total"] == 2
    assert res["scope"]["role"] == "patient"


def test_inbox_summary_unauthenticated_returns_401(client, db_session):
    test_client, _ = client
    res = test_client.get("/api/inbox/summary")
    assert res.status_code == 401
