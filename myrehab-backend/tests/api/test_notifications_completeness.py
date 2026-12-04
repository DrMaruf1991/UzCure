"""Contract tests for the hardened notifications surface.

Covers:
  - list returns paginated envelope + unread_count
  - filter by type + priority + unread_only
  - mark-all-read updates read_at AND status for every unread row
  - mark single + mark-all keep read_at and status in sync
  - DELETE soft-archives the row (status='archived'); audit row remains
  - unread-count reflects deletions/archives correctly
"""
import os
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api.deps import get_current_clinic_id, get_current_user
from app.db.database import SessionLocal
from app.main import app
from app.models.notification import Notification
from app.models.user import User


# These contract tests exercise the real notifications schema, including the
# JSONB `template_params` column — they cannot run on sqlite (testing.md: API
# tests hit the real Postgres instance). The conftest Postgres harness builds
# the schema + truncates between tests only when TEST_DATABASE_URL points at a
# dedicated test DB, so skip otherwise rather than fail on JSONB.
pytestmark = pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL"),
    reason="requires a dedicated Postgres test DB (set TEST_DATABASE_URL)",
)


@pytest.fixture
def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture
def client(db_session):
    # Use the app's real DB session (get_db is NOT overridden) so the request
    # path and the seeding fixture share one Postgres database. Only auth +
    # clinic context are stubbed.
    state = {"user": None, "clinic_id": 1}

    def override_get_current_clinic_id():
        return int(state["clinic_id"] or 1)

    def override_get_current_user():
        if state["user"] is None:
            raise HTTPException(status_code=401, detail="Unauthorized")
        return state["user"]

    app.dependency_overrides[get_current_clinic_id] = override_get_current_clinic_id
    app.dependency_overrides[get_current_user] = override_get_current_user

    with TestClient(app) as test_client:
        def auth_as(user: User):
            state["user"] = SimpleNamespace(
                id=user.id,
                role=user.role,
                is_active=True,
                full_name=user.full_name,
            )
        yield test_client, auth_as

    app.dependency_overrides.clear()


def _seed_user(db_session, role="patient"):
    user = User(role=role, is_active=True)
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _seed_notifications(db_session, user_id, count=3, notification_type="system", priority="normal"):
    ids = []
    for i in range(count):
        n = Notification(
            user_id=user_id,
            title=f"Notif {i}",
            body=f"Body {i}",
            notification_type=notification_type,
            priority=priority,
            status="pending",
        )
        db_session.add(n)
    db_session.commit()
    for n in (
        db_session.query(Notification).filter(Notification.user_id == user_id).all()
    ):
        ids.append(n.id)
    return ids


def test_list_returns_paginated_envelope_with_unread_count(client, db_session):
    test_client, auth_as = client
    user = _seed_user(db_session)
    _seed_notifications(db_session, user.id, count=5)

    auth_as(user)
    res = test_client.get("/api/notifications/?limit=2")
    assert res.status_code == 200
    payload = res.json()
    assert payload["total"] == 5
    assert payload["limit"] == 2
    assert payload["unread_count"] == 5
    assert len(payload["items"]) == 2
    assert all(item["read"] is False for item in payload["items"])


def test_list_filters_by_type_and_priority(client, db_session):
    test_client, auth_as = client
    user = _seed_user(db_session)
    _seed_notifications(db_session, user.id, count=2, notification_type="task_reminder", priority="normal")
    _seed_notifications(db_session, user.id, count=1, notification_type="doctor_message", priority="high")

    auth_as(user)
    by_type = test_client.get("/api/notifications/?type=doctor_message").json()
    assert by_type["total"] == 1
    assert by_type["items"][0]["type"] == "doctor_message"

    by_priority = test_client.get("/api/notifications/?priority=high").json()
    assert by_priority["total"] == 1
    assert by_priority["items"][0]["priority"] == "high"


@pytest.mark.parametrize("priority", ["low", "urgent", "invented"])
def test_priority_filter_rejects_values_absent_from_storage_contract(client, db_session, priority):
    test_client, auth_as = client
    auth_as(_seed_user(db_session))
    assert test_client.get("/api/notifications/", params={"priority": priority}).status_code == 422


def test_mark_single_syncs_read_at_and_status(client, db_session):
    test_client, auth_as = client
    user = _seed_user(db_session)
    ids = _seed_notifications(db_session, user.id, count=1)
    target = ids[0]

    auth_as(user)
    res = test_client.post(f"/api/notifications/{target}/read")
    assert res.status_code == 200

    row = db_session.query(Notification).filter(Notification.id == target).first()
    assert row.read_at is not None
    assert row.status == "read"


def test_mark_all_read_updates_all_unread(client, db_session):
    test_client, auth_as = client
    user = _seed_user(db_session)
    _seed_notifications(db_session, user.id, count=4)

    auth_as(user)
    res = test_client.post("/api/notifications/mark-all-read")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "marked_all_read"
    assert body["updated"] == 4

    count = test_client.get("/api/notifications/unread-count").json()["unread_count"]
    assert count == 0

    # All rows in DB should have status='read' too, not just read_at.
    statuses = {
        n.status for n in db_session.query(Notification).filter(Notification.user_id == user.id).all()
    }
    assert statuses == {"read"}


def test_mark_all_read_is_idempotent(client, db_session):
    test_client, auth_as = client
    user = _seed_user(db_session)
    _seed_notifications(db_session, user.id, count=2)

    auth_as(user)
    first = test_client.post("/api/notifications/mark-all-read").json()
    second = test_client.post("/api/notifications/mark-all-read").json()
    assert first["updated"] == 2
    assert second["updated"] == 0


def test_delete_soft_archives_and_drops_from_unread(client, db_session):
    test_client, auth_as = client
    user = _seed_user(db_session)
    ids = _seed_notifications(db_session, user.id, count=2)
    target = ids[0]

    auth_as(user)
    before = test_client.get("/api/notifications/unread-count").json()["unread_count"]
    assert before == 2

    res = test_client.delete(f"/api/notifications/{target}")
    assert res.status_code == 200
    assert res.json()["status"] == "archived"

    after = test_client.get("/api/notifications/unread-count").json()["unread_count"]
    assert after == 1

    row = db_session.query(Notification).filter(Notification.id == target).first()
    assert row is not None  # row persists for audit
    assert row.status == "archived"
    assert row.read_at is not None


def test_single_user_scope_isolates_notifications(client, db_session):
    """User A cannot read user B's notifications or mark them read."""
    test_client, auth_as = client
    user_a = _seed_user(db_session, role="patient")
    user_b = User(role="patient", is_active=True)
    db_session.add(user_b)
    db_session.commit()
    db_session.refresh(user_b)

    ids_b = _seed_notifications(db_session, user_b.id, count=1)

    auth_as(user_a)
    # A's list is empty
    assert test_client.get("/api/notifications/").json()["total"] == 0
    # A cannot mark B's notification read
    res = test_client.post(f"/api/notifications/{ids_b[0]}/read")
    assert res.status_code == 404


def test_unauthenticated_receives_401(client, db_session):
    test_client, _ = client
    res = test_client.get("/api/notifications/")
    assert res.status_code == 401
