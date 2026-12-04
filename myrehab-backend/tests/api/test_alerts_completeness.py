import pytest
from tests.fixture_schema import create_tables, drop_tables

"""Contract tests for the hardened alerts surface.

Covers the new behaviors shipped with the notifications+alerts completeness
sprint:
  - doctor list is paginated + filterable (severity, type)
  - /resolved returns only resolved alerts
  - /unread-count returns open + unacknowledged count
  - doctor endpoints are tenant-scoped via clinic_id
  - resolve auto-acknowledges if the ack step was skipped
  - patient /my supports pagination + include_resolved
  - cross-clinic doctor cannot see alerts for patients assigned elsewhere
"""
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
from app.models.notification import Notification, NotificationPreference
from app.models.doctor import Doctor
from app.models.doctor_patient import DoctorPatient
from app.models.doctor_patient_assignment_event import DoctorPatientAssignmentEvent
from app.models.doctor_review import DoctorReview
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
    state = {"user": None, "clinic_id": None}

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
    clinic_a = Clinic(name="Clinic A", slug="clinic-a", city="Tashkent", is_active=True)
    clinic_b = Clinic(name="Clinic B", slug="clinic-b", city="Samarkand", is_active=True)
    db_session.add_all([clinic_a, clinic_b])
    db_session.commit()
    for c in (clinic_a, clinic_b):
        db_session.refresh(c)

    patient_user = User(role="patient", is_active=True)
    doctor_user = User(role="doctor", is_active=True)
    other_doctor_user = User(role="doctor", is_active=True)
    db_session.add_all([patient_user, doctor_user, other_doctor_user])
    db_session.commit()

    patient = Patient(clinic_id=clinic_a.id, user_id=patient_user.id, enrollment_status="active")
    db_session.add(patient)

    db_session.add(Doctor(user_id=doctor_user.id, is_verified=True))
    db_session.add(Doctor(user_id=other_doctor_user.id, is_verified=True))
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
        "other_doctor_user": other_doctor_user,
        "patient": patient,
    }


def _raise_alert(test_client, type_="pain", severity="high", message="Pain spike"):
    res = test_client.post(
        "/api/alerts/",
        json={"type": type_, "message": message, "severity": severity},
    )
    assert res.status_code == 200, res.text
    return int(res.json()["alert_id"])


def test_new_alert_persists_indexed_patient_relationship(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)

    auth_as(ctx["patient_user"], clinic_id=ctx["clinic_a"].id)
    alert_id = _raise_alert(test_client)

    row = db_session.query(Notification).filter(Notification.id == alert_id).one()
    assert row.patient_id == ctx["patient"].id


def test_doctor_list_returns_paginated_envelope(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)

    auth_as(ctx["patient_user"], clinic_id=ctx["clinic_a"].id)
    _raise_alert(test_client, type_="pain", severity="high")
    _raise_alert(test_client, type_="fatigue", severity="low")
    _raise_alert(test_client, type_="red_flag", severity="critical")

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)
    res = test_client.get("/api/alerts/?limit=2")
    assert res.status_code == 200
    payload = res.json()
    assert payload["total"] == 3
    assert payload["limit"] == 2
    assert len(payload["items"]) == 2


def test_doctor_list_filters_by_severity(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)

    auth_as(ctx["patient_user"], clinic_id=ctx["clinic_a"].id)
    _raise_alert(test_client, severity="low")
    _raise_alert(test_client, severity="critical")

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)
    res = test_client.get("/api/alerts/?severity=critical")
    assert res.status_code == 200
    items = res.json()["items"]
    assert all(a["severity"] == "critical" for a in items)
    assert len(items) == 1


def test_doctor_list_filters_by_type(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)

    auth_as(ctx["patient_user"], clinic_id=ctx["clinic_a"].id)
    _raise_alert(test_client, type_="pain")
    _raise_alert(test_client, type_="red_flag")

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)
    res = test_client.get("/api/alerts/?type=red_flag")
    assert res.status_code == 200
    items = res.json()["items"]
    assert all(a["type"] == "red_flag" for a in items)


def test_unread_count_excludes_acknowledged(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)

    auth_as(ctx["patient_user"], clinic_id=ctx["clinic_a"].id)
    a1 = _raise_alert(test_client)
    _raise_alert(test_client)

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)
    before = test_client.get("/api/alerts/unread-count").json()["unread_count"]
    assert before == 2

    test_client.put(f"/api/alerts/{a1}/acknowledge")
    after = test_client.get("/api/alerts/unread-count").json()["unread_count"]
    assert after == 1


def test_resolved_history_and_auto_acknowledge(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)

    auth_as(ctx["patient_user"], clinic_id=ctx["clinic_a"].id)
    a1 = _raise_alert(test_client)

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)
    # Resolve without prior acknowledge — endpoint must auto-ack.
    res = test_client.put(f"/api/alerts/{a1}/resolve")
    assert res.status_code == 200

    resolved = test_client.get("/api/alerts/resolved")
    assert resolved.status_code == 200
    items = resolved.json()["items"]
    assert len(items) == 1
    assert items[0]["id"] == a1
    assert items[0]["is_resolved"] is True
    assert items[0]["acknowledged_at"] is not None
    assert items[0]["resolved_at"] is not None


def test_doctor_cannot_see_alerts_from_other_clinic(client, db_session):
    """Tenant isolation: doctor acting in clinic B must NOT receive alerts
    from clinic A even though the alert's patient belongs to clinic A."""
    test_client, auth_as = client
    ctx = _seed(db_session)

    auth_as(ctx["patient_user"], clinic_id=ctx["clinic_a"].id)
    _raise_alert(test_client)

    # Same doctor, but now viewing under clinic B context where they have
    # no DoctorPatient row.
    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_b"].id)
    res = test_client.get("/api/alerts/")
    assert res.status_code == 200
    assert res.json()["total"] == 0


def test_doctor_without_assignment_cannot_act_on_alert(client, db_session):
    """A doctor with no active DoctorPatient row in the caller's clinic
    must receive 403 on acknowledge/resolve."""
    test_client, auth_as = client
    ctx = _seed(db_session)

    auth_as(ctx["patient_user"], clinic_id=ctx["clinic_a"].id)
    a1 = _raise_alert(test_client)

    auth_as(ctx["other_doctor_user"], clinic_id=ctx["clinic_a"].id)
    res = test_client.put(f"/api/alerts/{a1}/acknowledge")
    assert res.status_code == 403


def test_system_admin_cannot_clinically_acknowledge_or_resolve_alert(client, db_session):
    """Platform administration is not a clinical disposition authority.

    The alert queue may be visible for operational oversight, but only the
    assigned verified doctor can record acknowledgement or resolution.
    """
    test_client, auth_as = client
    ctx = _seed(db_session)
    admin_user = User(role="admin", is_active=True)
    db_session.add(admin_user)
    db_session.commit()

    auth_as(ctx["patient_user"], clinic_id=ctx["clinic_a"].id)
    alert_id = _raise_alert(test_client)

    auth_as(admin_user, clinic_id=ctx["clinic_a"].id)
    acknowledge = test_client.put(f"/api/alerts/{alert_id}/acknowledge")
    resolve = test_client.put(f"/api/alerts/{alert_id}/resolve")

    assert acknowledge.status_code == 403
    assert resolve.status_code == 403


def test_patient_my_pagination_and_include_resolved(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)

    auth_as(ctx["patient_user"], clinic_id=ctx["clinic_a"].id)
    a1 = _raise_alert(test_client)
    _raise_alert(test_client)
    _raise_alert(test_client)

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)
    test_client.put(f"/api/alerts/{a1}/resolve")

    auth_as(ctx["patient_user"], clinic_id=ctx["clinic_a"].id)
    default = test_client.get("/api/alerts/my").json()
    assert default["total"] == 2  # resolved excluded by default

    with_resolved = test_client.get("/api/alerts/my?include_resolved=true").json()
    assert with_resolved["total"] == 3
