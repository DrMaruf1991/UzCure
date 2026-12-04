from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.endpoints import mdt
from app.models.mdt import MdtChatMessage, MdtMeeting, MdtTeam


class _Query:
    def __init__(self, result):
        self._result = result

    def filter(self, *args, **kwargs):
        return self

    def first(self):
        return self._result


class _FakeDB:
    def __init__(self, meeting, team=None):
        self._meeting = meeting
        self._team = team
        self.committed = False
        self.refreshed = False

    def query(self, model):
        if model is MdtMeeting:
            return _Query(self._meeting)
        if model is MdtTeam:
            return _Query(self._team)
        raise AssertionError(f"Unexpected model query: {model}")

    def commit(self):
        self.committed = True

    def refresh(self, _obj):
        self.refreshed = True


def test_meeting_create_rejects_past_date():
    with pytest.raises(ValidationError):
        mdt.MdtMeetingCreate(
            team_id=1,
            meeting_date=datetime.now(timezone.utc) - timedelta(minutes=5),
            meeting_type="regular",
        )


def test_meeting_create_rejects_naive_datetime():
    with pytest.raises(ValidationError):
        mdt.MdtMeetingCreate(
            team_id=1,
            meeting_date=datetime.now().replace(tzinfo=None),
            meeting_type="regular",
        )


def test_meeting_create_normalizes_meeting_type():
    payload = mdt.MdtMeetingCreate(
        team_id=1,
        meeting_date=datetime.now(timezone.utc) + timedelta(minutes=5),
        meeting_type="URGENT",
    )
    assert payload.meeting_type == "urgent"


def test_status_transition_matrix():
    assert mdt._is_valid_meeting_status_transition("scheduled", "in_progress") is True
    assert mdt._is_valid_meeting_status_transition("scheduled", "completed") is False
    assert mdt._is_valid_meeting_status_transition("in_progress", "completed") is True
    assert mdt._is_valid_meeting_status_transition("completed", "cancelled") is False


def test_update_meeting_rejects_invalid_status_transition(monkeypatch):
    meeting = SimpleNamespace(
        id=10,
        team_id=1,
        status="scheduled",
        meeting_date=datetime.now(timezone.utc) + timedelta(minutes=30),
        discussion_notes=None,
        decisions=None,
        action_items=None,
        attendees=None,
        follow_up_date=None,
        follow_up_notes=None,
    )
    db = _FakeDB(meeting)
    monkeypatch.setattr(mdt, "_verify_mdt_access", lambda *args, **kwargs: None)

    with pytest.raises(HTTPException) as exc:
        mdt.update_meeting(
            meeting_id=10,
            data=mdt.MdtMeetingUpdate(status="completed"),
            current_user=SimpleNamespace(id=1, role="doctor"),
            db=db,
            clinic_id=1,
        )

    assert exc.value.status_code == 409
    assert db.committed is False


class _FakeMessageDB:
    def __init__(self, message):
        self._message = message
        self.committed = False
        self.refreshed = False

    def query(self, model):
        if model is MdtChatMessage:
            return _Query(self._message)
        raise AssertionError(f"Unexpected model query: {model}")

    def commit(self):
        self.committed = True

    def refresh(self, _obj):
        self.refreshed = True


def test_edit_chat_message_allows_within_1_day(monkeypatch):
    message = SimpleNamespace(
        id=2,
        team_id=1,
        sender_id=7,
        is_deleted=False,
        content="old",
        created_at=datetime.now(timezone.utc) - timedelta(hours=23),
        edited_at=None,
        message_type="text",
        reply_to_message_id=None,
    )
    db = _FakeMessageDB(message)
    monkeypatch.setattr(mdt, "_verify_mdt_access", lambda *args, **kwargs: None)
    monkeypatch.setattr(mdt, "_build_chat_message_response", lambda db, msg, current_user_id: msg)

    result = mdt.edit_team_chat_message(
        team_id=1,
        message_id=2,
        data=mdt.MdtChatMessageUpdate(content="updated"),
        current_user=SimpleNamespace(id=7, role="doctor"),
        db=db,
        clinic_id=1,
    )

    assert result.content == "updated"
    assert db.committed is True


def test_edit_chat_message_handles_non_utc_timestamps(monkeypatch):
    tz_plus_5 = timezone(timedelta(hours=5))
    message = SimpleNamespace(
        id=3,
        team_id=1,
        sender_id=9,
        is_deleted=False,
        content="old",
        created_at=datetime.now(tz_plus_5) - timedelta(minutes=10),
        edited_at=None,
        message_type="text",
        reply_to_message_id=None,
    )
    db = _FakeMessageDB(message)
    monkeypatch.setattr(mdt, "_verify_mdt_access", lambda *args, **kwargs: None)
    monkeypatch.setattr(mdt, "_build_chat_message_response", lambda db, msg, current_user_id: msg)

    result = mdt.edit_team_chat_message(
        team_id=1,
        message_id=3,
        data=mdt.MdtChatMessageUpdate(content="updated"),
        current_user=SimpleNamespace(id=9, role="doctor"),
        db=db,
        clinic_id=1,
    )

    assert result.content == "updated"
    assert db.committed is True


def test_edit_chat_message_allows_just_under_1_day(monkeypatch):
    message = SimpleNamespace(
        id=4,
        team_id=1,
        sender_id=8,
        is_deleted=False,
        content="old",
        created_at=datetime.now(timezone.utc) - timedelta(hours=23, minutes=59, seconds=50),
        edited_at=None,
        message_type="text",
        reply_to_message_id=None,
    )
    db = _FakeMessageDB(message)
    monkeypatch.setattr(mdt, "_verify_mdt_access", lambda *args, **kwargs: None)
    monkeypatch.setattr(mdt, "_build_chat_message_response", lambda db, msg, current_user_id: msg)

    result = mdt.edit_team_chat_message(
        team_id=1,
        message_id=4,
        data=mdt.MdtChatMessageUpdate(content="updated"),
        current_user=SimpleNamespace(id=8, role="doctor"),
        db=db,
        clinic_id=1,
    )

    assert result.content == "updated"
    assert db.committed is True


def test_edit_chat_message_blocks_after_1_day(monkeypatch):
    message = SimpleNamespace(
        id=5,
        team_id=1,
        sender_id=8,
        is_deleted=False,
        content="old",
        created_at=datetime.now(timezone.utc) - timedelta(days=1, minutes=1),
        edited_at=None,
        message_type="text",
        reply_to_message_id=None,
    )
    db = _FakeMessageDB(message)
    monkeypatch.setattr(mdt, "_verify_mdt_access", lambda *args, **kwargs: None)

    with pytest.raises(HTTPException) as exc:
        mdt.edit_team_chat_message(
            team_id=1,
            message_id=5,
            data=mdt.MdtChatMessageUpdate(content="updated"),
            current_user=SimpleNamespace(id=8, role="doctor"),
            db=db,
            clinic_id=1,
        )

    assert exc.value.status_code == 400


def test_cancel_meeting_rejects_completed(monkeypatch):
    meeting = SimpleNamespace(id=22, team_id=1, status="completed")
    db = _FakeDB(meeting)
    monkeypatch.setattr(mdt, "_verify_mdt_access", lambda *args, **kwargs: None)

    with pytest.raises(HTTPException) as exc:
        mdt.cancel_meeting(
            meeting_id=22,
            current_user=SimpleNamespace(id=1, role="doctor"),
            db=db,
            clinic_id=1,
        )

    assert exc.value.status_code == 409
    assert db.committed is False

