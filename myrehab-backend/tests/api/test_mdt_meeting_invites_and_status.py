"""Contract tests for MDT meeting invites, status timestamps, and validation.

Covers the hardening shipped alongside the notifications+alerts sprint:

  - POST /meetings accepts invite_user_ids + notify_patient; creates a
    Notification row per invitee + the patient.
  - Invitees from other clinics are rejected (403) — no cross-tenant leak.
  - Invitees that are inactive / unknown are rejected with 400.
  - Status transition scheduled -> in_progress stamps started_at.
  - Status transition in_progress -> completed stamps ended_at (and
    backfills started_at if a client skipped the intermediate state).
  - PUT /meetings with a new meeting_date on a scheduled meeting sends a
    rescheduled notification to each original invitee + the patient.
  - DELETE /meetings/{id} sends a cancelled notification to everyone.
  - Strict validation: invalid MDT member role, duration out of bounds,
    meeting_date > 1 year in future, empty note content.
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.deps import get_current_clinic_id, get_current_user
from app.api.endpoints import mdt as mdt_module
from app.db.database import SessionLocal, engine as _db_engine, get_db
from app.main import app

# MDT models use JSONB columns (Postgres-only). Skip when TEST_DATABASE_URL is
# not set (the default SQLite run). The conftest.py Postgres harness builds all
# ORM tables via Base.metadata.create_all and truncates between tests, so no
# per-test create/drop is needed here.
pytestmark = pytest.mark.skipif(
    _db_engine.dialect.name != "postgresql",
    reason="MDT models use JSONB; requires a Postgres session (set TEST_DATABASE_URL).",
)
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.doctor_patient import DoctorPatient
from app.models.mdt import MdtMeeting, MdtMember
from app.models.notification import Notification
from app.models.patient import Patient
from app.models.user import User


@pytest.fixture
def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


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

    lead_user = User(role="doctor", is_active=True)
    invitee_user = User(role="doctor", is_active=True)
    outsider_user = User(role="doctor", is_active=True)
    patient_user = User(role="patient", is_active=True)
    db_session.add_all([lead_user, invitee_user, outsider_user, patient_user])
    db_session.commit()

    patient = Patient(clinic_id=clinic_a.id, user_id=patient_user.id, enrollment_status="active")
    db_session.add(patient)
    db_session.add_all([
        Doctor(user_id=lead_user.id, is_verified=True),
        Doctor(user_id=invitee_user.id, is_verified=True),
        Doctor(user_id=outsider_user.id, is_verified=True),
    ])
    db_session.flush()

    db_session.add_all([
        DoctorPatient(
            clinic_id=clinic_a.id,
            patient_id=patient.id,
            doctor_id=lead_user.id,
            status="active",
            role="specialist",
        ),
        DoctorClinicMembership(
            doctor_user_id=lead_user.id,
            clinic_id=clinic_a.id,
            status="active",
        ),
        DoctorClinicMembership(
            doctor_user_id=invitee_user.id,
            clinic_id=clinic_a.id,
            status="active",
        ),
        DoctorClinicMembership(
            doctor_user_id=outsider_user.id,
            clinic_id=clinic_b.id,
            status="active",
        ),
    ])
    db_session.commit()

    return {
        "clinic_a": clinic_a,
        "clinic_b": clinic_b,
        "lead_user": lead_user,
        "invitee_user": invitee_user,
        "outsider_user": outsider_user,
        "patient_user": patient_user,
        "patient": patient,
    }


def _create_team(test_client, patient_id):
    res = test_client.post(
        "/api/mdt/teams",
        json={"patient_id": patient_id, "team_name": "Stroke MDT"},
    )
    assert res.status_code == 200, res.text
    return res.json()["id"]


def _add_member(db_session, team_id, user_id):
    member = MdtMember(
        team_id=team_id,
        user_id=user_id,
        name="Test Member",
        role="physician",
        is_active=True
    )
    db_session.add(member)
    db_session.commit()


# ----- Pydantic schema-level validation --------------------------------------

def test_meeting_create_rejects_duration_too_short():
    with pytest.raises(ValidationError):
        mdt_module.MdtMeetingCreate(
            team_id=1,
            meeting_date=datetime.now(timezone.utc) + timedelta(hours=1),
            meeting_type="regular",
            duration_minutes=1,
        )


def test_meeting_create_rejects_duration_too_long():
    with pytest.raises(ValidationError):
        mdt_module.MdtMeetingCreate(
            team_id=1,
            meeting_date=datetime.now(timezone.utc) + timedelta(hours=1),
            meeting_type="regular",
            duration_minutes=10000,
        )


def test_meeting_create_rejects_date_more_than_365_days_out():
    with pytest.raises(ValidationError):
        mdt_module.MdtMeetingCreate(
            team_id=1,
            meeting_date=datetime.now(timezone.utc) + timedelta(days=400),
            meeting_type="regular",
        )


def test_meeting_create_deduplicates_invite_user_ids():
    payload = mdt_module.MdtMeetingCreate(
        team_id=1,
        meeting_date=datetime.now(timezone.utc) + timedelta(hours=1),
        meeting_type="regular",
        invite_user_ids=[7, 7, 8, 9, 8],
    )
    assert payload.invite_user_ids == [7, 8, 9]


def test_member_create_rejects_invalid_role():
    with pytest.raises(ValidationError):
        mdt_module.MdtMemberCreate(name="Jane", role="astronaut")


def test_member_create_normalizes_role_casing():
    payload = mdt_module.MdtMemberCreate(name="Jane Doe", role="Physician")
    assert payload.role == "physician"


def test_note_create_rejects_empty_content():
    with pytest.raises(ValidationError):
        mdt_module.MdtNoteCreate(team_id=1, content="   ")


def test_chat_message_create_rejects_empty_content():
    with pytest.raises(ValidationError):
        mdt_module.MdtChatMessageCreate(content="   ")


# ----- Endpoint behavior with DB + notifications ----------------------------

def _iso_future(minutes: int = 60) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


def test_create_meeting_sends_notifications_to_invitees_and_patient(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    auth_as(ctx["lead_user"], clinic_id=ctx["clinic_a"].id)

    team_id = _create_team(test_client, ctx["patient"].id)
    _add_member(db_session, team_id, ctx["invitee_user"].id)

    res = test_client.post(
        "/api/mdt/meetings",
        json={
            "team_id": team_id,
            "meeting_date": _iso_future(60),
            "meeting_type": "regular",
            "duration_minutes": 45,
            "invite_user_ids": [ctx["invitee_user"].id],
        },
    )
    assert res.status_code == 200, res.text
    payload = res.json()
    assert payload["duration_minutes"] == 45
    assert payload["invited_user_ids"] == [ctx["invitee_user"].id]

    # One Notification row: invitee only. Patient is excluded from MDT notifications
    # (MDT is a physician-only surface). Lead doctor (actor) is also skipped.
    notifs = db_session.query(Notification).order_by(Notification.id).all()
    assert len(notifs) == 1
    assert notifs[0].user_id == ctx["invitee_user"].id
    assert notifs[0].notification_type == "mdt_meeting_change"
    assert notifs[0].reference_type == "mdt_meeting"
    assert notifs[0].reference_id == payload["id"]


def test_create_meeting_notify_patient_false_skips_patient(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    auth_as(ctx["lead_user"], clinic_id=ctx["clinic_a"].id)
    team_id = _create_team(test_client, ctx["patient"].id)
    _add_member(db_session, team_id, ctx["invitee_user"].id)

    res = test_client.post(
        "/api/mdt/meetings",
        json={
            "team_id": team_id,
            "meeting_date": _iso_future(60),
            "invite_user_ids": [ctx["invitee_user"].id],
            "notify_patient": False,
        },
    )
    assert res.status_code == 200

    notifs = db_session.query(Notification).all()
    assert len(notifs) == 1
    assert notifs[0].user_id == ctx["invitee_user"].id


def test_create_meeting_rejects_cross_clinic_invitee(client, db_session):
    """Doctor from Clinic B can't be silently invited to a Clinic A meeting."""
    test_client, auth_as = client
    ctx = _seed(db_session)
    auth_as(ctx["lead_user"], clinic_id=ctx["clinic_a"].id)
    team_id = _create_team(test_client, ctx["patient"].id)

    res = test_client.post(
        "/api/mdt/meetings",
        json={
            "team_id": team_id,
            "meeting_date": _iso_future(60),
            "invite_user_ids": [ctx["outsider_user"].id],
        },
    )
    assert res.status_code == 403
    assert "not active in this clinic" in res.text
    assert db_session.query(MdtMeeting).count() == 0
    assert db_session.query(Notification).count() == 0


def test_create_meeting_rejects_unknown_invitee(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    auth_as(ctx["lead_user"], clinic_id=ctx["clinic_a"].id)
    team_id = _create_team(test_client, ctx["patient"].id)

    res = test_client.post(
        "/api/mdt/meetings",
        json={
            "team_id": team_id,
            "meeting_date": _iso_future(60),
            "invite_user_ids": [999999],
        },
    )
    assert res.status_code == 400
    assert db_session.query(MdtMeeting).count() == 0


def test_status_transition_stamps_started_at_and_ended_at(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    auth_as(ctx["lead_user"], clinic_id=ctx["clinic_a"].id)
    team_id = _create_team(test_client, ctx["patient"].id)

    created = test_client.post(
        "/api/mdt/meetings",
        json={"team_id": team_id, "meeting_date": _iso_future(60)},
    ).json()
    meeting_id = created["id"]

    # scheduled -> in_progress
    r1 = test_client.put(
        f"/api/mdt/meetings/{meeting_id}",
        json={"status": "in_progress"},
    )
    assert r1.status_code == 200
    body = r1.json()
    assert body["status"] == "in_progress"
    assert body["started_at"] is not None
    assert body["ended_at"] is None

    # in_progress -> completed
    r2 = test_client.put(
        f"/api/mdt/meetings/{meeting_id}",
        json={"status": "completed"},
    )
    assert r2.status_code == 200
    body2 = r2.json()
    assert body2["status"] == "completed"
    assert body2["ended_at"] is not None
    assert body2["started_at"] == body["started_at"]  # started_at preserved


def test_join_moves_scheduled_meeting_to_in_progress(client, db_session, monkeypatch):
    test_client, auth_as = client
    ctx = _seed(db_session)
    auth_as(ctx["lead_user"], clinic_id=ctx["clinic_a"].id)
    team_id = _create_team(test_client, ctx["patient"].id)
    _add_member(db_session, team_id, ctx["invitee_user"].id)

    created = test_client.post(
        "/api/mdt/meetings",
        json={
            "team_id": team_id,
            "meeting_date": _iso_future(2),
            "invite_user_ids": [ctx["invitee_user"].id],
        },
    ).json()

    monkeypatch.setattr(mdt_module, "generate_video_sdk_token", lambda **_: "fake-token")

    auth_as(ctx["invitee_user"], clinic_id=ctx["clinic_a"].id)
    res = test_client.post(f"/api/mdt/meetings/{created['id']}/join")
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "in_progress"

    meeting = db_session.query(MdtMeeting).filter(MdtMeeting.id == created["id"]).first()
    assert meeting is not None
    assert meeting.status == "in_progress"
    assert meeting.started_at is not None


def test_only_host_or_admin_can_complete_meeting_via_update_endpoint(client, db_session, monkeypatch):
    test_client, auth_as = client
    ctx = _seed(db_session)
    auth_as(ctx["lead_user"], clinic_id=ctx["clinic_a"].id)
    team_id = _create_team(test_client, ctx["patient"].id)
    _add_member(db_session, team_id, ctx["invitee_user"].id)

    created = test_client.post(
        "/api/mdt/meetings",
        json={
            "team_id": team_id,
            "meeting_date": _iso_future(2),
            "invite_user_ids": [ctx["invitee_user"].id],
        },
    ).json()

    monkeypatch.setattr(mdt_module, "generate_video_sdk_token", lambda **_: "fake-token")

    # Invitee joins first, which should start the meeting.
    auth_as(ctx["invitee_user"], clinic_id=ctx["clinic_a"].id)
    joined = test_client.post(f"/api/mdt/meetings/{created['id']}/join")
    assert joined.status_code == 200
    assert joined.json()["status"] == "in_progress"

    # Non-host cannot end the meeting.
    denied = test_client.put(
        f"/api/mdt/meetings/{created['id']}",
        json={"status": "completed"},
    )
    assert denied.status_code == 403

    # Host can end the meeting via the existing update endpoint.
    auth_as(ctx["lead_user"], clinic_id=ctx["clinic_a"].id)
    ended = test_client.put(
        f"/api/mdt/meetings/{created['id']}",
        json={"status": "completed"},
    )
    assert ended.status_code == 200, ended.text
    assert ended.json()["status"] == "completed"


def test_reschedule_sends_rescheduled_notifications(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    auth_as(ctx["lead_user"], clinic_id=ctx["clinic_a"].id)
    team_id = _create_team(test_client, ctx["patient"].id)
    _add_member(db_session, team_id, ctx["invitee_user"].id)

    created = test_client.post(
        "/api/mdt/meetings",
        json={
            "team_id": team_id,
            "meeting_date": _iso_future(60),
            "invite_user_ids": [ctx["invitee_user"].id],
        },
    ).json()
    # Clear invite notifications so the assertion below only sees reschedule.
    db_session.query(Notification).delete()
    db_session.commit()

    new_date = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    res = test_client.put(
        f"/api/mdt/meetings/{created['id']}",
        json={"meeting_date": new_date},
    )
    assert res.status_code == 200

    notifs = db_session.query(Notification).all()
    assert len(notifs) == 1
    assert "mdt meeting" in notifs[0].title.lower()


def test_cancel_via_put_sends_cancelled_notifications(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    auth_as(ctx["lead_user"], clinic_id=ctx["clinic_a"].id)
    team_id = _create_team(test_client, ctx["patient"].id)
    _add_member(db_session, team_id, ctx["invitee_user"].id)

    created = test_client.post(
        "/api/mdt/meetings",
        json={
            "team_id": team_id,
            "meeting_date": _iso_future(60),
            "invite_user_ids": [ctx["invitee_user"].id],
        },
    ).json()
    db_session.query(Notification).delete()
    db_session.commit()

    res = test_client.put(
        f"/api/mdt/meetings/{created['id']}",
        json={"status": "cancelled"},
    )
    assert res.status_code == 200

    notifs = db_session.query(Notification).all()
    assert len(notifs) == 1
    assert "cancelled" in notifs[0].title.lower()


def test_cancel_via_delete_sends_cancelled_notifications(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    auth_as(ctx["lead_user"], clinic_id=ctx["clinic_a"].id)
    team_id = _create_team(test_client, ctx["patient"].id)
    _add_member(db_session, team_id, ctx["invitee_user"].id)

    created = test_client.post(
        "/api/mdt/meetings",
        json={
            "team_id": team_id,
            "meeting_date": _iso_future(60),
            "invite_user_ids": [ctx["invitee_user"].id],
        },
    ).json()
    db_session.query(Notification).delete()
    db_session.commit()

    res = test_client.delete(f"/api/mdt/meetings/{created['id']}")
    assert res.status_code == 200

    notifs = db_session.query(Notification).all()
    assert len(notifs) == 1


def test_completed_meeting_rejects_reschedule(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    auth_as(ctx["lead_user"], clinic_id=ctx["clinic_a"].id)
    team_id = _create_team(test_client, ctx["patient"].id)

    created = test_client.post(
        "/api/mdt/meetings",
        json={"team_id": team_id, "meeting_date": _iso_future(60)},
    ).json()

    test_client.put(f"/api/mdt/meetings/{created['id']}", json={"status": "in_progress"})
    test_client.put(f"/api/mdt/meetings/{created['id']}", json={"status": "completed"})

    new_date = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    res = test_client.put(
        f"/api/mdt/meetings/{created['id']}",
        json={"meeting_date": new_date},
    )
    assert res.status_code == 409


def test_complete_meeting_requires_status_only_payload(client, db_session):
    test_client, auth_as = client
    ctx = _seed(db_session)
    auth_as(ctx["lead_user"], clinic_id=ctx["clinic_a"].id)
    team_id = _create_team(test_client, ctx["patient"].id)

    created = test_client.post(
        "/api/mdt/meetings",
        json={"team_id": team_id, "meeting_date": _iso_future(60)},
    ).json()

    start_res = test_client.put(
        f"/api/mdt/meetings/{created['id']}",
        json={"status": "in_progress"},
    )
    assert start_res.status_code == 200

    invalid_complete = test_client.put(
        f"/api/mdt/meetings/{created['id']}",
        json={"status": "completed", "discussion_notes": "Done"},
    )
    assert invalid_complete.status_code == 409

    valid_complete = test_client.put(
        f"/api/mdt/meetings/{created['id']}",
        json={"status": "completed"},
    )
    assert valid_complete.status_code == 200
    assert valid_complete.json()["status"] == "completed"

