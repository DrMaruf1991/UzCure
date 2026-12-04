import pytest
from tests.fixture_schema import create_tables, drop_tables

"""E2E-style notification/alert role flow tests (excluding nurse/caregiver)."""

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


def _seed_core_context(db_session):
    clinic = Clinic(name="Role Flow Clinic", slug="role-flow-clinic", city="Tashkent", is_active=True)
    db_session.add(clinic)
    db_session.commit()
    db_session.refresh(clinic)

    patient_user = User(role="patient", is_active=True)
    doctor_user = User(role="doctor", is_active=True)
    admin_user = User(role="admin", is_active=True)
    clinic_admin_user = User(role="clinic_admin", is_active=True)
    db_session.add_all([patient_user, doctor_user, admin_user, clinic_admin_user])
    db_session.commit()

    patient = Patient(clinic_id=clinic.id, user_id=patient_user.id, enrollment_status="active")
    db_session.add(patient)

    doctor_profile = Doctor(user_id=doctor_user.id, is_verified=True)
    db_session.add(doctor_profile)

    # Persist staged rows so generated IDs are available for FK links.
    db_session.flush()

    assignment = DoctorPatient(
        clinic_id=clinic.id,
        patient_id=patient.id,
        doctor_id=doctor_user.id,
        status="active",
        role="specialist",
    )
    db_session.add(assignment)
    db_session.commit()

    return {
        "clinic": clinic,
        "patient_user": patient_user,
        "doctor_user": doctor_user,
        "admin_user": admin_user,
        "clinic_admin_user": clinic_admin_user,
        "patient": patient,
    }


def test_patient_doctor_alert_lifecycle_e2e(client, db_session):
    test_client, auth_as = client
    ctx = _seed_core_context(db_session)

    auth_as(ctx["patient_user"], clinic_id=ctx["clinic"].id)
    create_res = test_client.post(
        "/api/alerts/",
        json={"type": "pain", "message": "Pain spiked", "severity": "high"},
    )
    assert create_res.status_code == 200
    alert_id = int(create_res.json()["alert_id"])

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic"].id)
    list_res = test_client.get("/api/alerts/")
    assert list_res.status_code == 200
    list_payload = list_res.json()
    assert "items" in list_payload and list_payload["total"] >= 1
    assert any(a["id"] == alert_id for a in list_payload["items"])

    ack_res = test_client.put(f"/api/alerts/{alert_id}/acknowledge")
    assert ack_res.status_code == 200
    assert ack_res.json()["status"] == "acknowledged"

    resolve_res = test_client.put(f"/api/alerts/{alert_id}/resolve")
    assert resolve_res.status_code == 200
    assert resolve_res.json()["status"] == "resolved"

    # Open list should now exclude the resolved alert; /resolved should include it.
    open_after_resolve = test_client.get("/api/alerts/")
    assert open_after_resolve.status_code == 200
    assert not any(a["id"] == alert_id for a in open_after_resolve.json()["items"])

    resolved_res = test_client.get("/api/alerts/resolved")
    assert resolved_res.status_code == 200
    resolved_payload = resolved_res.json()
    assert any(a["id"] == alert_id for a in resolved_payload["items"])

    auth_as(ctx["patient_user"], clinic_id=ctx["clinic"].id)
    my_res = test_client.get("/api/alerts/my?include_resolved=true")
    assert my_res.status_code == 200
    my_payload = my_res.json()
    assert any(a["id"] == alert_id and a["is_resolved"] is True for a in my_payload["items"])


def test_alert_role_boundaries_admin_and_clinic_admin(client, db_session):
    test_client, auth_as = client
    ctx = _seed_core_context(db_session)

    auth_as(ctx["patient_user"], clinic_id=ctx["clinic"].id)
    created = test_client.post(
        "/api/alerts/",
        json={"type": "fatigue", "message": "Severe fatigue", "severity": "medium"},
    )
    alert_id = int(created.json()["alert_id"])

    # Patient cannot run doctor actions.
    patient_ack = test_client.put(f"/api/alerts/{alert_id}/acknowledge")
    assert patient_ack.status_code == 403

    # Clinic admin is intentionally not part of doctor alert lifecycle.
    auth_as(ctx["clinic_admin_user"], clinic_id=ctx["clinic"].id)
    clinic_admin_list = test_client.get("/api/alerts/")
    assert clinic_admin_list.status_code == 403

    # The system admin is refused too (pinned 200 "via require_verified_doctor()
    # policy" until 2026-09-29): alerts are clinical content and system
    # administration is not clinical access (app/api/deps/patient_access.py).
    auth_as(ctx["admin_user"], clinic_id=ctx["clinic"].id)
    admin_list = test_client.get("/api/alerts/")
    assert admin_list.status_code == 403


def test_notifications_endpoints_for_active_roles_e2e(client, db_session):
    test_client, auth_as = client
    ctx = _seed_core_context(db_session)

    db_session.add_all(
        [
            Notification(
                user_id=ctx["patient_user"].id,
                title="Task reminder",
                body="Do your rehab tasks",
                notification_type="task_reminder",
                priority="normal",
                status="pending",
            ),
            Notification(
                user_id=ctx["admin_user"].id,
                title="System report",
                body="Nightly job completed",
                notification_type="system",
                priority="normal",
                status="pending",
            ),
        ]
    )
    db_session.commit()

    # Patient generic + patient-screen notification APIs.
    auth_as(ctx["patient_user"], clinic_id=ctx["clinic"].id)
    patient_generic = test_client.get("/api/notifications/")
    assert patient_generic.status_code == 200
    patient_payload = patient_generic.json()
    assert patient_payload["total"] >= 1
    assert patient_payload["unread_count"] >= 1

    patient_screen = test_client.get("/api/patient/notifications")
    assert patient_screen.status_code == 200
    payload = patient_screen.json()
    assert "notifications" in payload
    assert payload["total_count"] >= 1

    # Admin can use generic notifications.
    auth_as(ctx["admin_user"], clinic_id=ctx["clinic"].id)
    admin_prefs = test_client.get("/api/notifications/preferences")
    assert admin_prefs.status_code == 200

    admin_notifs = test_client.get("/api/notifications/")
    assert admin_notifs.status_code == 200
    assert any(item["title"] == "System report" for item in admin_notifs.json()["items"])

    # Clinic admin can also use generic notifications.
    auth_as(ctx["clinic_admin_user"], clinic_id=ctx["clinic"].id)
    clinic_admin_prefs = test_client.get("/api/notifications/preferences")
    assert clinic_admin_prefs.status_code == 200

    clinic_admin_notifs = test_client.get("/api/notifications/")
    assert clinic_admin_notifs.status_code == 200

