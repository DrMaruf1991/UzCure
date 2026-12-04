from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import jwt
import pytest
from fastapi import HTTPException, Response

from app.api.endpoints import auth
from app.core.config import settings
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_refresh_token,
    decode_token,
)
from app.schemas.responses import AuthSessionContextResponse


def _encode(payload: dict) -> str:
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def test_access_token_declares_access_type():
    token = create_access_token(subject="1", role="patient", sid="7")
    assert decode_token(token)["type"] == "access"


def test_refresh_token_is_never_an_access_token():
    token, _, _ = create_refresh_token(subject="1", role="patient", sid="7")
    with pytest.raises(HTTPException) as exc:
        decode_token(token)
    assert exc.value.status_code == 401


def test_phase_one_accepts_untyped_legacy_access_only_before_explicit_cutoff(monkeypatch):
    monkeypatch.setattr(
        settings,
        "LEGACY_UNTYPED_ACCESS_TOKENS_UNTIL",
        datetime.now(timezone.utc) + timedelta(minutes=5),
    )
    legacy = _encode(
        {
            "sub": "1",
            "sid": "7",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        }
    )
    assert decode_token(legacy)["sub"] == "1"


# Parametrize values are built at collection, minutes to hours before the test runs. A time in them is a
# callable the test resolves when it runs: a refresh token stamped "expires in five minutes" at collection
# is already expired by then, and would be refused for its expiry instead of for its type.
def _run_time(value):
    return value() if callable(value) else value


@pytest.mark.parametrize("cutoff", [None, lambda: datetime.now(timezone.utc) - timedelta(seconds=1)])
def test_untyped_legacy_access_fails_closed_without_live_cutoff(monkeypatch, cutoff):
    monkeypatch.setattr(settings, "LEGACY_UNTYPED_ACCESS_TOKENS_UNTIL", _run_time(cutoff))
    legacy = _encode(
        {
            "sub": "1",
            "sid": "7",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        }
    )
    with pytest.raises(HTTPException) as exc:
        decode_token(legacy)
    assert exc.value.status_code == 401


def test_refresh_token_requires_expiry():
    missing_exp = _encode({"type": "refresh", "sub": "1", "sid": "7", "jti": "test-jti"})
    with pytest.raises(HTTPException) as exc:
        decode_refresh_token(missing_exp)
    assert exc.value.status_code == 401


@pytest.mark.parametrize(
    "payload",
    [
        {"type": "access", "sub": "1", "sid": "7"},
        {"type": "access", "sub": "1", "sid": "7", "exp": "not-a-number"},
        {
            "type": "refresh",
            "sub": "1",
            "sid": "7",
            "exp": lambda: datetime.now(timezone.utc) + timedelta(minutes=5),
        },
    ],
)
def test_invalid_access_claims_fail_closed(payload):
    payload = {key: _run_time(value) for key, value in payload.items()}
    with pytest.raises(HTTPException) as exc:
        decode_token(_encode(payload))
    assert exc.value.status_code == 401


def test_session_context_whitelists_fields_and_redacts_unauthorized_clinic():
    expected_expiry = datetime.now(timezone.utc) + timedelta(minutes=5)
    token = create_access_token(
        subject="11", role="patient", sid="7", expires_delta=timedelta(minutes=5)
    )
    user = SimpleNamespace(
        id=11,
        role="patient",
        preferred_language="ru",
        current_has_clinic_access=False,
        full_name="Must not leak",
        phone="+998000000000",
    )
    clinic = SimpleNamespace(id=99, slug="private-clinic")

    result = auth.session_context(
        request=SimpleNamespace(cookies={}),
        response=Response(),
        token=token,
        current_user=user,
        clinic=clinic,
    )
    validated = AuthSessionContextResponse.model_validate(result).model_dump()

    assert set(validated) == {
        "authenticated",
        "user_id",
        "role",
        "current_clinic_id",
        "current_clinic_slug",
        "workspace_context_available",
        "workspace_read_only",
        # Whether the session came from the credential-free "explore a
        # workspace" path, so the client can mark demonstration data on screen.
        # A boolean about the session, carrying no PHI.
        "workspace_session",
        # A doctor who has not chosen a specialty yet (ADD-SPEC-005). A boolean about the
        # session's owner, carrying no PHI; the client shows the selection step first.
        "specialty_required",
        "csrf_token",
        "preferred_language",
        "access_expires_at",
    }
    assert validated["current_clinic_id"] is None
    assert validated["current_clinic_slug"] is None
    assert validated["workspace_read_only"] is False
    assert abs((validated["access_expires_at"] - expected_expiry).total_seconds()) < 3
    assert "full_name" not in validated
    assert "phone" not in validated


def test_session_context_normalizes_unsupported_locale():
    token = create_access_token(subject="11", role="admin", sid="7")
    user = SimpleNamespace(
        id=11,
        role="admin",
        preferred_language="xx",
        current_has_clinic_access=True,
    )
    clinic = SimpleNamespace(id=2, slug="default")
    result = auth.session_context(
        request=SimpleNamespace(cookies={}),
        response=Response(),
        token=token,
        current_user=user,
        clinic=clinic,
    )
    assert result["preferred_language"] == "en"
    assert result["current_clinic_id"] == 2
