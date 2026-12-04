from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.endpoints.teleconsult import _assert_session_window_open


def _session(*, scheduled_at: datetime, duration_minutes: int = 30):
    return SimpleNamespace(scheduled_at=scheduled_at, duration_minutes=duration_minutes)


def test_session_window_rejects_before_start() -> None:
    scheduled_at = datetime.now(timezone.utc) + timedelta(minutes=10)
    session = _session(scheduled_at=scheduled_at, duration_minutes=30)

    with pytest.raises(HTTPException) as exc:
        _assert_session_window_open(session, now=datetime.now(timezone.utc))

    assert exc.value.status_code == 409
    assert "not started" in str(exc.value.detail).lower()


def test_session_window_allows_inside_interval() -> None:
    now = datetime.now(timezone.utc)
    scheduled_at = now - timedelta(minutes=10)
    session = _session(scheduled_at=scheduled_at, duration_minutes=30)

    _assert_session_window_open(session, now=now)


def test_session_window_allows_five_minutes_before_start() -> None:
    now = datetime.now(timezone.utc)
    scheduled_at = now + timedelta(minutes=4)
    session = _session(scheduled_at=scheduled_at, duration_minutes=30)

    _assert_session_window_open(session, now=now)


def test_session_window_rejects_after_end() -> None:
    now = datetime.now(timezone.utc)
    scheduled_at = now - timedelta(minutes=40)
    session = _session(scheduled_at=scheduled_at, duration_minutes=30)

    with pytest.raises(HTTPException) as exc:
        _assert_session_window_open(session, now=now)

    assert exc.value.status_code == 409
    assert "ended" in str(exc.value.detail).lower()

