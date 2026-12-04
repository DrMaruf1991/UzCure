"""MDT notifications are written AS their recipient, inside a clinic the recipient belongs to.

Found on staging 2026-09-24: POST /api/mdt/sessions answered 500 — "new row violates
row-level security policy for table notifications". The recipient policy lets a
notification row be written only with app.user_id = its recipient and app.clinic_id =
a clinic that recipient belongs to, and the MDT inserts ran as the caller. The test
database role bypasses RLS, so this records the identity each notification row is
flushed under instead (the policy itself is covered by
tests/migrations/test_rls_notification_recipient_postgres.py)."""

import os
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
        reason="shares the PostgreSQL MDT fixtures",
    ),
]

from app.db.database import SessionLocal
from app.models.notification import Notification
from tests.api.mdt_record_world import build_world, make_client


@pytest.fixture
def world():
    db = SessionLocal()
    try:
        w = build_world(db)
        db.commit()
        return w
    finally:
        db.close()


@pytest.fixture
def flushed_as():
    """(recipient, app.user_id, app.clinic_id) for every Notification row flushed."""
    seen = []

    def record(session, _context):
        rows = [o for o in session.new if isinstance(o, Notification)]
        if rows:
            user, clinic = session.connection().exec_driver_sql(
                "select current_setting('app.user_id', true), current_setting('app.clinic_id', true)"
            ).one()
            seen.extend((n.user_id, user or "", clinic or "") for n in rows)

    event.listen(SessionLocal, "after_flush", record)
    yield seen
    event.remove(SessionLocal, "after_flush", record)


def test_scheduling_writes_each_invitation_notice_as_its_recipient(world, flushed_as):
    client = make_client()
    client.as_doctor(world.owner, world.clinic, "Dr Owner")
    response = client.post("/api/mdt/sessions", json={
        "patient_id": world.patient, "source_scope": "assigned", "conference_type": "case_review",
        "scheduled_start": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        "question": "Can intensity safely increase?", "reason_referral": "Plateau",
        "invited_doctor_ids": [world.colleague, world.outside],
    })
    assert response.status_code == 200, response.text

    assert sorted(flushed_as) == sorted([
        (world.colleague, str(world.colleague), ""),  # same clinic: the request's own clinic context
        (world.outside, str(world.outside), str(world.outside_clinic)),  # outside: their own clinic
    ])


def test_inviting_more_writes_the_notice_as_its_recipient(world, flushed_as):
    client = make_client()
    client.as_doctor(world.owner, world.clinic, "Dr Owner")
    response = client.post(f"/api/mdt/sessions/{world.session}/invite",
                           json={"invited_doctor_ids": [world.stranger], "channel": "in_app"})
    assert response.status_code == 200, response.text
    assert flushed_as == [(world.stranger, str(world.stranger), "")]


def test_an_access_request_notice_is_written_as_the_owner_in_the_owners_clinic(world, flushed_as):
    client = make_client()
    client.as_doctor(world.outside, world.outside_clinic, "Dr Outside")
    response = client.post("/api/mdt/access-requests", json={
        "remote_patient_id": "UZ-1042", "owning_clinic_id": world.clinic, "owning_doctor_id": world.owner,
        "requested_scope": "full_case", "reason": "Neurology second opinion",
        "clinical_question": "Is the gait plateau neurological?", "urgency": "routine",
    })
    assert response.status_code == 200, response.text
    assert flushed_as == [(world.owner, str(world.owner), str(world.clinic))]
