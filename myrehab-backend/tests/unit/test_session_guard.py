"""Fail-closed session/account guard tests."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from app.core.session_guard import session_auth_failure


@dataclass
class _User:
    id: int
    is_active: bool = True


@dataclass
class _Session:
    id: int
    user_id: int
    revoked_at: object = None
    is_active: bool = True
    expires_at: object = None


class _FakeQuery:
    def __init__(self, row):
        self._row = row

    def filter(self, *conditions):
        return self

    def first(self):
        return self._row


class _FakeDB:
    def __init__(self, session_row):
        self._session_row = session_row

    def query(self, *args, **kwargs):
        return _FakeQuery(self._session_row)


def _live_session() -> _Session:
    return _Session(
        id=5,
        user_id=1,
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
    )


def test_missing_user_is_invalid():
    assert session_auth_failure(_FakeDB(None), user=None, sid=None) == "invalid_token"


def test_deactivated_user_denied():
    assert (
        session_auth_failure(_FakeDB(None), user=_User(1, is_active=False), sid=5)
        == "account_deactivated"
    )


def test_missing_or_unparseable_sid_denied():
    assert session_auth_failure(_FakeDB(None), user=_User(1), sid=None) == "session_revoked"
    assert session_auth_failure(_FakeDB(None), user=_User(1), sid="not-an-int") == "session_revoked"


def test_live_session_allowed():
    assert session_auth_failure(_FakeDB(_live_session()), user=_User(1), sid=5) is None


def test_revoked_missing_inactive_and_expired_sessions_denied():
    revoked = _live_session()
    revoked.revoked_at = datetime.now(timezone.utc)
    inactive = _live_session()
    inactive.is_active = False
    expired = _live_session()
    expired.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)

    for row in (revoked, None, inactive, expired):
        assert session_auth_failure(_FakeDB(row), user=_User(1), sid=5) == "session_revoked"
