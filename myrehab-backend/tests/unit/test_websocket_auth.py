from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.core.security import create_access_token
from app.core.websocket_auth import (
    get_token_clinic_id,
    require_live_websocket_session,
    require_token_clinic,
)
from app.models.user import User


class _Query:
    def __init__(self, row):
        self.row = row

    def filter(self, *conditions):
        return self

    def first(self):
        return self.row


class _DB:
    def __init__(self, user, session):
        self.user = user
        self.session = session
        self.expire_calls = 0

    def expire_all(self):
        self.expire_calls += 1

    def query(self, model):
        return _Query(self.user if model is User else self.session)


def _state():
    user = SimpleNamespace(id=1, is_active=True, must_change_password=False)
    session = SimpleNamespace(
        id=7,
        user_id=1,
        is_active=True,
        revoked_at=None,
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
    )
    token = create_access_token(subject="1", role="patient", sid="7")
    return _DB(user, session), token


def test_each_event_reloads_and_accepts_a_live_session():
    db, token = _state()
    _, user = require_live_websocket_session(db, token)
    assert user.id == 1
    assert db.expire_calls == 1


@pytest.mark.parametrize("failure", ["revoked", "inactive", "expired", "deactivated"])
def test_each_event_fails_closed_after_authorization_changes(failure):
    db, token = _state()
    require_live_websocket_session(db, token)
    if failure == "revoked":
        db.session.revoked_at = datetime.now(timezone.utc)
    elif failure == "inactive":
        db.session.is_active = False
    elif failure == "expired":
        db.session.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    else:
        db.user.is_active = False

    with pytest.raises(HTTPException) as exc:
        require_live_websocket_session(db, token)
    assert exc.value.status_code in {401, 403}
    assert db.expire_calls == 2


def test_a_user_holding_a_temporary_password_is_refused():
    db, token = _state()
    db.user.must_change_password = True
    with pytest.raises(HTTPException) as exc:
        require_live_websocket_session(db, token)
    assert exc.value.status_code == 403
    assert exc.value.detail == "password_change_required"


def test_expired_access_token_is_rejected_on_next_event():
    db, _ = _state()
    token = create_access_token(
        subject="1", role="patient", sid="7", expires_delta=timedelta(seconds=-1)
    )
    with pytest.raises(HTTPException) as exc:
        require_live_websocket_session(db, token)
    assert exc.value.status_code == 401


@pytest.mark.parametrize("claim", [None, True, 0, -1, "bad", 7.0, 7.9, "+7", " 7"])
def test_missing_or_invalid_token_clinic_fails_closed(claim):
    with pytest.raises(HTTPException) as exc:
        get_token_clinic_id({"current_clinic_id": claim})
    assert exc.value.status_code == 401


def test_token_clinic_mismatch_fails_closed():
    with pytest.raises(HTTPException) as exc:
        require_token_clinic({"current_clinic_id": 7}, 8)
    assert exc.value.status_code == 401


def test_token_clinic_match_is_accepted():
    require_token_clinic({"current_clinic_id": "7"}, 7)


@pytest.mark.parametrize("claim_name", ["sub", "sid"])
@pytest.mark.parametrize("invalid_value", [True, 1.0, 1.9, "+1", " 1"])
def test_identity_claims_reject_non_strict_integers(claim_name, invalid_value):
    db, _ = _state()
    payload = {
        "type": "access",
        "sub": "1",
        "sid": "7",
        "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
    }
    payload[claim_name] = invalid_value
    from app.core.config import settings
    import jwt

    token = jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    with pytest.raises(HTTPException):
        require_live_websocket_session(db, token)
