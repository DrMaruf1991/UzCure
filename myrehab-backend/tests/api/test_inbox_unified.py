"""Contract tests for the unified Inbox API (/api/inbox).

Covers the merged feed, unread-count aggregator, and action endpoints that
route by ``item_type`` + ``raw_id`` to the underlying alerts/notifications
tables. Follows the in-memory SQLite / dependency-override pattern used by
``tests/api/test_inbox_summary.py`` so the two suites share setup shape.
"""

from __future__ import annotations
import pytest


from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Dict

from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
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
    state: Dict[str, object] = {"user": None, "clinic_id": 1}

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

    # ``require_verified_doctor`` is defined as a factory; the dependency
    # it returns internally calls ``get_current_user``. Overriding the
    # inner dep (already done above) is enough to drive the doctor-gated
    # endpoints — the role check then runs against the fake user we
    # inject, and the Doctor.is_verified probe hits the real DB row we
    # create in ``_seed``.

    with TestClient(app) as test_client:

        def auth_as(user: User, *, clinic_id: int) -> None:
            state["user"] = SimpleNamespace(
                id=user.id,
                role=user.role,
                is_active=True,
                full_name=getattr(user, "full_name", None),
                current_clinic=SimpleNamespace(id=clinic_id),
            )
            state["clinic_id"] = clinic_id

        yield test_client, auth_as

    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Seed helpers
# ---------------------------------------------------------------------------


def _seed(db_session) -> dict:
    clinic_a = Clinic(name="A", slug="a", city="Tashkent", is_active=True)
    clinic_b = Clinic(name="B", slug="b", city="Samarkand", is_active=True)
    db_session.add_all([clinic_a, clinic_b])
    db_session.commit()
    for c in (clinic_a, clinic_b):
        db_session.refresh(c)

    patient_user = User(role="patient", is_active=True)
    doctor_user = User(role="doctor", is_active=True)
    nurse_user = User(role="nurse", is_active=True)
    caregiver_user = User(role="caregiver", is_active=True)
    admin_user = User(role="admin", is_active=True)
    unverified_doctor_user = User(role="doctor", is_active=True)
    unassigned_doctor_user = User(role="doctor", is_active=True)
    db_session.add_all(
        [
            patient_user,
            doctor_user,
            nurse_user,
            caregiver_user,
            admin_user,
            unverified_doctor_user,
            unassigned_doctor_user,
        ]
    )
    db_session.commit()

    patient = Patient(clinic_id=clinic_a.id, user_id=patient_user.id, enrollment_status="active")
    db_session.add(patient)
    db_session.add(Doctor(user_id=doctor_user.id, is_verified=True))
    db_session.add(Doctor(user_id=unverified_doctor_user.id, is_verified=False))
    db_session.add(Doctor(user_id=unassigned_doctor_user.id, is_verified=True))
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
        "nurse_user": nurse_user,
        "caregiver_user": caregiver_user,
        "admin_user": admin_user,
        "unverified_doctor_user": unverified_doctor_user,
        "unassigned_doctor_user": unassigned_doctor_user,
        "patient": patient,
    }


def _make_alert(
    db_session,
    patient_id: int,
    *,
    severity: str = "high",
    alert_type: str = "pain",
    acknowledged: bool = False,
    resolved: bool = False,
):
    # Phase 10: alert == Notification(reference_type="alert_legacy") fanned out
    # to the patient's active doctor(s).
    a = ac.create_alert(
        db_session,
        patient_id=patient_id,
        type=alert_type,
        message="Pain spike",
        severity=severity,
    )
    if acknowledged and a is not None:
        ac.acknowledge(a, a.user_id)
        db_session.commit()
    if resolved and a is not None:
        ac.resolve(a, a.user_id)
        db_session.commit()
    if a is not None:
        db_session.refresh(a)
    return a


def _make_notif(
    db_session,
    user_id: int,
    *,
    read: bool = False,
    archived: bool = False,
    notification_type: str = "task_reminder",
    priority: str = "normal",
) -> Notification:
    now = datetime.now(timezone.utc)
    status_val = "archived" if archived else ("read" if read else "pending")
    n = Notification(
        user_id=user_id,
        title="T",
        body="B",
        notification_type=notification_type,
        priority=priority,
        status=status_val,
        read_at=now if (read or archived) else None,
    )
    db_session.add(n)
    db_session.commit()
    db_session.refresh(n)
    return n


# ---------------------------------------------------------------------------
# GET /api/inbox/
# ---------------------------------------------------------------------------


def test_inbox_feed_doctor_sees_alerts_and_notifications(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)

    _make_alert(db_session, ctx["patient"].id, severity="critical")
    _make_alert(db_session, ctx["patient"].id, severity="high")
    _make_notif(db_session, ctx["doctor_user"].id)

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)
    res = test_client.get("/api/inbox/", params={"status_filter": "unread"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["total"] == 3
    assert body["unread_count"] == 3
    # Unresolved alerts contribute to unresolved_count for doctors.
    assert body["unresolved_count"] == 2
    # Sorted: critical alert first, then high alert, then info notification.
    severities = [it["severity"] for it in body["items"]]
    assert severities[0] == "critical"
    assert severities[1] == "high"
    sources = [it["source"] for it in body["items"]]
    assert sources.count("alert") == 2
    assert sources.count("notification") == 1


def test_inbox_feed_patient_sees_own_alerts_and_notifications(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)

    _make_alert(db_session, ctx["patient"].id)
    _make_notif(db_session, ctx["patient_user"].id)

    auth_as(ctx["patient_user"], clinic_id=ctx["clinic_a"].id)
    body = test_client.get("/api/inbox/").json()
    assert body["total"] == 2
    # Patients are not doctors so unresolved_count must be 0.
    assert body["unresolved_count"] == 0


def test_inbox_feed_keeps_backfilled_alert_patient_scope(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    legacy = Notification(
        user_id=ctx["doctor_user"].id,
        patient_id=None,
        title="Legacy alert",
        body="Backfilled row",
        notification_type="pain",
        priority="high",
        reference_type=ac.ALERT_REFERENCE_TYPE,
        template_params={"patient_id": ctx["patient"].id, "alert_severity": "high"},
        status="pending",
        is_resolved=False,
    )
    db_session.add(legacy)
    db_session.commit()

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)
    payload = test_client.get("/api/inbox/").json()

    assert payload["total"] == 1
    assert payload["items"][0]["patient_id"] == ctx["patient"].id


def test_inbox_feed_nurse_sees_only_notifications(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)

    _make_alert(db_session, ctx["patient"].id)  # nurse must NOT see this
    _make_notif(db_session, ctx["nurse_user"].id)

    auth_as(ctx["nurse_user"], clinic_id=ctx["clinic_a"].id)
    body = test_client.get("/api/inbox/").json()
    assert body["total"] == 1
    assert body["items"][0]["source"] == "notification"


def test_inbox_feed_filter_by_category(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)

    _make_alert(db_session, ctx["patient"].id, alert_type="pain")  # safety
    _make_alert(
        db_session, ctx["patient"].id, alert_type="medication_interaction"
    )  # drug_interaction
    _make_notif(db_session, ctx["doctor_user"].id, notification_type="eb_urgent")  # evidence

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)
    res = test_client.get("/api/inbox/", params={"category": "drug_interaction"}).json()
    assert res["total"] == 1
    assert res["items"][0]["category"] == "drug_interaction"

    res2 = test_client.get("/api/inbox/", params={"category": "evidence"}).json()
    assert res2["total"] == 1
    assert res2["items"][0]["source"] == "notification"


def test_inbox_feed_filter_by_severity(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)

    _make_alert(db_session, ctx["patient"].id, severity="critical")
    _make_alert(db_session, ctx["patient"].id, severity="low")

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)
    res = test_client.get("/api/inbox/", params={"severity": "critical"}).json()
    assert res["total"] == 1
    assert res["items"][0]["severity"] == "critical"


def test_inbox_feed_preserves_authorized_plan_review_target(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    notification = Notification(
        user_id=ctx["doctor_user"].id,
        patient_id=ctx["patient"].id,
        title="Plan needs your review",
        body="Review before approval.",
        template_key="plan_pending_ai_approval",
        template_params={"job_id": "job-review-123", "patient_id": ctx["patient"].id},
        notification_type="plan_pending_approval",
        priority="high",
        reference_type="plan_job",
        status="pending",
    )
    db_session.add(notification)
    db_session.commit()

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)
    response = test_client.get("/api/inbox/", params={"lang": "uz"})

    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["patient_id"] == ctx["patient"].id
    assert item["reference_type"] == "plan_job"
    assert item["template_key"] == "plan_pending_ai_approval"
    assert item["template_params"]["job_id"] == "job-review-123"
    assert item["title"].endswith("reabilitatsiya rejasi tayyor")
    assert "Tasdiqlashdan oldin" in item["body"]
    assert "Plan needs your review" not in item["title"]


def test_inbox_feed_unread_count_matches_page_response(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)

    _make_alert(db_session, ctx["patient"].id)
    _make_alert(db_session, ctx["patient"].id, acknowledged=True)
    _make_notif(db_session, ctx["doctor_user"].id)
    _make_notif(db_session, ctx["doctor_user"].id, read=True)

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)
    feed = test_client.get("/api/inbox/", params={"status_filter": "all"}).json()
    count = test_client.get("/api/inbox/unread-count").json()
    assert count["unread_count"] == feed["unread_count"]


def test_inbox_feed_paginates_without_changing_full_scope_counts(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)

    for index in range(7):
        _make_notif(
            db_session,
            ctx["doctor_user"].id,
            read=index in {1, 5},
            priority="high" if index < 3 else "normal",
        )

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)
    first = test_client.get("/api/inbox/", params={"page": 1, "limit": 3}).json()
    last = test_client.get("/api/inbox/", params={"page": 3, "limit": 3}).json()

    assert first["total"] == last["total"] == 7
    assert first["unread_count"] == last["unread_count"] == 5
    assert first["unresolved_count"] == last["unresolved_count"] == 0
    assert first["page"] == 1 and first["limit"] == 3 and first["has_more"] is True
    assert last["page"] == 3 and last["limit"] == 3 and last["has_more"] is False
    assert len(first["items"]) == 3
    assert len(last["items"]) == 1
    assert {item["item_id"] for item in first["items"]}.isdisjoint(
        {item["item_id"] for item in last["items"]}
    )


def test_inbox_feed_applies_filters_before_pagination(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    for _ in range(4):
        _make_notif(db_session, ctx["doctor_user"].id, priority="urgent")
    for _ in range(3):
        _make_notif(db_session, ctx["doctor_user"].id, priority="normal")

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)
    payload = test_client.get(
        "/api/inbox/",
        params={"severity": "critical", "status_filter": "unread", "page": 2, "limit": 3},
    ).json()

    assert payload["total"] == 4
    assert payload["unread_count"] == 4
    assert len(payload["items"]) == 1
    assert all(item["severity"] == "critical" for item in payload["items"])


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({"status_filter": "unknown"}, "status_filter"),
        ({"severity": "urgent"}, "severity"),
        ({"category": "unknown"}, "category"),
        ({"page": 0}, "page"),
        ({"limit": 101}, "limit"),
    ],
)
def test_inbox_feed_rejects_invalid_pagination_and_filter_values(client, db_session, params, field):
    test_client, auth_as = client
    ctx = _seed(db_session)
    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)

    response = test_client.get("/api/inbox/", params=params)

    assert response.status_code == 422
    assert field in response.text


def test_inbox_feed_uses_two_bounded_notification_selects(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    for _ in range(25):
        _make_notif(db_session, ctx["doctor_user"].id)
    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)

    notification_selects = []

    def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
        normalized = statement.lower()
        if normalized.lstrip().startswith("select") and "from notifications" in normalized:
            notification_selects.append(normalized)

    event.listen(db_session.bind, "before_cursor_execute", capture)
    try:
        response = test_client.get("/api/inbox/", params={"limit": 5, "lang": "en"})
    finally:
        event.remove(db_session.bind, "before_cursor_execute", capture)

    assert response.status_code == 200
    assert len(response.json()["items"]) == 5
    assert len(notification_selects) == 2
    assert "limit" in notification_selects[1]


def test_inbox_feed_unauthenticated_returns_401(client, db_session):
    test_client, _ = client
    res = test_client.get("/api/inbox/")
    assert res.status_code == 401


# ---------------------------------------------------------------------------
# POST /api/inbox/{item_type}/{item_id}/read
# ---------------------------------------------------------------------------


def test_mark_alert_read_acknowledges_without_resolving(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    alert = _make_alert(db_session, ctx["patient"].id)
    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)

    res = test_client.post(f"/api/inbox/alert/{alert.id}/read")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "acknowledged"
    assert body["item_id"] == f"alert:{alert.id}"

    db_session.expire_all()
    refreshed = db_session.query(Notification).filter(Notification.id == alert.id).first()
    assert refreshed.acknowledged_at is not None
    assert refreshed.is_resolved is False  # read ≠ resolve


def test_mark_alert_read_idempotent(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    alert = _make_alert(db_session, ctx["patient"].id, acknowledged=True)
    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)

    res = test_client.post(f"/api/inbox/alert/{alert.id}/read")
    assert res.status_code == 200
    assert res.json()["status"] == "already_read"
    assert res.json()["updated"] == 0


@pytest.mark.parametrize(
    "actor_key",
    ["patient_user", "nurse_user", "caregiver_user", "admin_user", "unverified_doctor_user"],
)
def test_alert_mutations_reject_callers_without_clinical_authority(client, db_session, actor_key):
    test_client, auth_as = client
    ctx = _seed(db_session)
    alert = _make_alert(db_session, ctx["patient"].id)
    auth_as(ctx[actor_key], clinic_id=ctx["clinic_a"].id)

    assert test_client.post(f"/api/inbox/alert/{alert.id}/read").status_code == 403
    assert test_client.post(f"/api/inbox/alert/{alert.id}/resolve").status_code == 403

    db_session.expire_all()
    unchanged = db_session.get(Notification, alert.id)
    assert unchanged.acknowledged_at is None
    assert unchanged.is_resolved is False


@pytest.mark.parametrize("clinic_key", ["clinic_a", "clinic_b"])
def test_alert_mutations_reject_unassigned_or_cross_clinic_doctor(client, db_session, clinic_key):
    test_client, auth_as = client
    ctx = _seed(db_session)
    alert = _make_alert(db_session, ctx["patient"].id)
    actor = ctx["unassigned_doctor_user"] if clinic_key == "clinic_a" else ctx["doctor_user"]
    auth_as(actor, clinic_id=ctx[clinic_key].id)

    assert test_client.post(f"/api/inbox/alert/{alert.id}/read").status_code == 403
    assert test_client.post(f"/api/inbox/alert/{alert.id}/resolve").status_code == 403

    db_session.expire_all()
    unchanged = db_session.get(Notification, alert.id)
    assert unchanged.acknowledged_at is None
    assert unchanged.is_resolved is False


def test_mark_notification_read_sets_read_at_and_status(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    notif = _make_notif(db_session, ctx["patient_user"].id)
    auth_as(ctx["patient_user"], clinic_id=ctx["clinic_a"].id)

    res = test_client.post(f"/api/inbox/notification/{notif.id}/read")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "read"

    db_session.expire_all()
    refreshed = db_session.query(Notification).filter(Notification.id == notif.id).first()
    assert refreshed.read_at is not None
    assert refreshed.status == "read"


def test_mark_read_rejects_invalid_item_type(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)

    res = test_client.post("/api/inbox/foo/1/read")
    assert res.status_code == 400


# ---------------------------------------------------------------------------
# POST /api/inbox/alert/{id}/resolve
# ---------------------------------------------------------------------------


def test_resolve_alert_as_doctor_sets_resolved_fields(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    alert = _make_alert(db_session, ctx["patient"].id)
    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)

    res = test_client.post(f"/api/inbox/alert/{alert.id}/resolve")
    assert res.status_code == 200
    assert res.json()["status"] == "resolved"

    db_session.expire_all()
    refreshed = db_session.query(Notification).filter(Notification.id == alert.id).first()
    assert refreshed.is_resolved is True
    assert refreshed.resolved_at is not None
    assert refreshed.resolved_by == ctx["doctor_user"].id
    # Resolve implies acknowledge when the doctor skipped that step.
    assert refreshed.acknowledged_at is not None
    assert refreshed.acknowledged_by == ctx["doctor_user"].id

    repeated = test_client.post(f"/api/inbox/alert/{alert.id}/resolve")
    assert repeated.status_code == 200
    assert repeated.json()["status"] == "resolved"


def test_resolve_alert_rejected_for_patient(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    alert = _make_alert(db_session, ctx["patient"].id)
    auth_as(ctx["patient_user"], clinic_id=ctx["clinic_a"].id)

    res = test_client.post(f"/api/inbox/alert/{alert.id}/resolve")
    assert res.status_code == 403


def test_resolve_rejects_notification_source(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    notif = _make_notif(db_session, ctx["doctor_user"].id)
    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)

    res = test_client.post(f"/api/inbox/notification/{notif.id}/resolve")
    assert res.status_code == 400


# ---------------------------------------------------------------------------
# POST /api/inbox/notification/{id}/archive
# ---------------------------------------------------------------------------


def test_archive_notification_sets_archived_status(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    notif = _make_notif(db_session, ctx["patient_user"].id)
    auth_as(ctx["patient_user"], clinic_id=ctx["clinic_a"].id)

    res = test_client.post(f"/api/inbox/notification/{notif.id}/archive")
    assert res.status_code == 200
    assert res.json()["status"] == "archived"

    db_session.expire_all()
    refreshed = db_session.query(Notification).filter(Notification.id == notif.id).first()
    assert refreshed.status == "archived"
    assert refreshed.read_at is not None


def test_archive_rejects_alert_source(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    alert = _make_alert(db_session, ctx["patient"].id)
    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)

    res = test_client.post(f"/api/inbox/alert/{alert.id}/archive")
    assert res.status_code == 400


# ---------------------------------------------------------------------------
# POST /api/inbox/mark-all-read
# ---------------------------------------------------------------------------


def test_mark_all_read_bulk_updates_both_tables(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)

    # 2 unack alerts + 1 already-ack (should not re-update)
    _make_alert(db_session, ctx["patient"].id)
    _make_alert(db_session, ctx["patient"].id)
    _make_alert(db_session, ctx["patient"].id, acknowledged=True)

    # 3 unread notifications + 1 already-read
    _make_notif(db_session, ctx["doctor_user"].id)
    _make_notif(db_session, ctx["doctor_user"].id)
    _make_notif(db_session, ctx["doctor_user"].id)
    _make_notif(db_session, ctx["doctor_user"].id, read=True)

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)
    res = test_client.post("/api/inbox/mark-all-read")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "marked_all_read"
    assert body["alerts_updated"] == 2
    assert body["notifications_updated"] == 3
    assert body["updated"] == 5

    # After the bulk write, the unread-count should drop to 0.
    db_session.expire_all()
    count = test_client.get("/api/inbox/unread-count").json()
    assert count["unread_count"] == 0


def test_mark_all_read_for_nurse_only_touches_notifications(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)

    _make_alert(db_session, ctx["patient"].id)  # nurse never owns this
    _make_notif(db_session, ctx["nurse_user"].id)

    auth_as(ctx["nurse_user"], clinic_id=ctx["clinic_a"].id)
    res = test_client.post("/api/inbox/mark-all-read").json()
    assert res["alerts_updated"] == 0
    assert res["notifications_updated"] == 1


@pytest.mark.parametrize(
    "actor_key", ["patient_user", "nurse_user", "caregiver_user", "admin_user"]
)
def test_mark_all_read_never_acknowledges_alerts_for_non_doctors(client, db_session, actor_key):
    test_client, auth_as = client
    ctx = _seed(db_session)
    alert = _make_alert(db_session, ctx["patient"].id)
    _make_notif(db_session, ctx[actor_key].id)
    auth_as(ctx[actor_key], clinic_id=ctx["clinic_a"].id)

    result = test_client.post("/api/inbox/mark-all-read")
    assert result.status_code == 200
    assert result.json()["alerts_updated"] == 0
    assert result.json()["notifications_updated"] == 1

    db_session.expire_all()
    assert db_session.get(Notification, alert.id).acknowledged_at is None


def test_mark_all_read_only_acknowledges_assigned_clinic_alerts(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    alert = _make_alert(db_session, ctx["patient"].id)
    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_b"].id)

    result = test_client.post("/api/inbox/mark-all-read")
    assert result.status_code == 200
    assert result.json()["alerts_updated"] == 0
    db_session.expire_all()
    assert db_session.get(Notification, alert.id).acknowledged_at is None


# ---------------------------------------------------------------------------
# GET /api/inbox/unread-count
# ---------------------------------------------------------------------------


def test_unread_count_by_severity_breakdown(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)

    _make_alert(db_session, ctx["patient"].id, severity="critical")
    _make_alert(db_session, ctx["patient"].id, severity="high")
    _make_alert(db_session, ctx["patient"].id, severity="high")
    _make_notif(db_session, ctx["doctor_user"].id, priority="urgent")

    auth_as(ctx["doctor_user"], clinic_id=ctx["clinic_a"].id)
    body = test_client.get("/api/inbox/unread-count").json()
    assert body["unread_count"] == 4
    assert body["unresolved_alert_count"] == 3
    assert body["by_severity"].get("critical") == 2  # one alert + one urgent notif
    assert body["by_severity"].get("high") == 2


def test_unresolved_alert_count_zero_for_non_doctor(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    _make_alert(db_session, ctx["patient"].id)

    auth_as(ctx["patient_user"], clinic_id=ctx["clinic_a"].id)
    body = test_client.get("/api/inbox/unread-count").json()
    assert body["unresolved_alert_count"] == 0
