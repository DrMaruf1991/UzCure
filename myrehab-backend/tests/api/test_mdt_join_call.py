"""POST /api/mdt/sessions/{id}/join puts every participant in one Zoom call."""

import os

import jwt
import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
        reason="shares the PostgreSQL MDT fixtures",
    ),
]

from app.db.database import SessionLocal
from app.models.mdt_coordination import MdtCaseConference
from tests.api.mdt_record_world import build_world, make_client

SECRET = "fake_sdk_secret_32_chars_long_12345678"


@pytest.fixture(autouse=True)
def zoom_keys(monkeypatch):
    monkeypatch.setattr("app.services.zoom_video_sdk.SDK_KEY", "fake_sdk_key_32_chars_long_12345678")
    monkeypatch.setattr("app.services.zoom_video_sdk.SDK_SECRET", SECRET)


@pytest.fixture
def world():
    db = SessionLocal()
    try:
        w = build_world(db)
        db.commit()
        return w
    finally:
        db.close()


def _join(client, world, user_id, clinic_id, name):
    client.as_doctor(user_id, clinic_id, name)
    return client.post(f"/api/mdt/sessions/{world.session}/join").json()


def test_every_participant_gets_the_same_call(world):
    client = make_client()
    joined = [
        _join(client, world, world.owner, world.clinic, "Dr Owner"),
        _join(client, world, world.colleague, world.clinic, "Dr Colleague"),
        _join(client, world, world.outside, world.outside_clinic, "Dr Outside"),
    ]
    claims = [jwt.decode(j["video_sdk"]["token"], SECRET, algorithms=["HS256"]) for j in joined]

    assert {c["session_key"] for c in claims} == {f"mdt-{world.session}"}
    assert {c["tpc"] for c in claims} == {f"mdt_{world.meeting}"}
    assert [c["role_type"] for c in claims] == [1, 0, 0]
    assert all((c["video_webrtc_mode"], c["audio_webrtc_mode"]) == (1, 1) for c in claims)
    assert [j["display_name"] for j in joined] == ["Dr Owner", "Dr Colleague", "Dr Outside"]


@pytest.mark.parametrize("status", ["completed", "cancelled"])
def test_a_closed_case_has_no_call(world, status):
    db = SessionLocal()
    db.get(MdtCaseConference, world.session).status = status
    db.commit()
    db.close()
    body = _join(make_client(), world, world.owner, world.clinic, "Dr Owner")
    assert body == {"join_allowed": False, "reason": "closed", "session_id": world.session}
