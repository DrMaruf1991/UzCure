"""Contract tests for the cookie-fed /api/auth/refresh flow.

Web clients no longer need to send the refresh token in the request
body — it can ride along in the httpOnly ``mr_rt`` cookie. The body
fallback stays for mobile / API callers.
"""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.endpoints import auth
from app.core.config import settings
from app.schemas.auth import RefreshTokenRequest


class _NoopDB:
    def query(self, *_):
        class _Q:
            def filter(self, *_a, **_kw):
                return self
            def first(self):
                return None
        return _Q()

    def commit(self):
        pass


class _FakeResponse:
    def __init__(self):
        self.set_calls = []
    def set_cookie(self, **kwargs):
        self.set_calls.append(kwargs)
    def delete_cookie(self, **kwargs):
        pass


def _fake_request(cookies=None):
    return SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        headers={"user-agent": "pytest"},
        cookies=cookies or {},
    )


def _fake_clinic():
    return SimpleNamespace(id=1, name="Test", slug="test", is_active=True)


def test_refresh_reads_token_from_cookie_when_body_empty():
    """Body missing + cookie present must reach decode_refresh_token (and
    fail there since we pass an obviously invalid value)."""
    request = _fake_request(cookies={settings.COOKIE_NAME_REFRESH: "cookie-rt"})
    payload = RefreshTokenRequest(refresh_token=None)

    with pytest.raises(HTTPException) as exc:
        auth.refresh.__wrapped__(
            request=request,
            response=_FakeResponse(),
            payload=payload,
            db=_NoopDB(),
            clinic=_fake_clinic(),
        )
    # Anything other than 400 (MISSING_REFRESH_TOKEN) means the cookie
    # fallback worked — we got past the missing-token guard.
    assert exc.value.status_code != 400


def test_refresh_rejects_when_neither_body_nor_cookie_present():
    request = _fake_request(cookies={})
    payload = RefreshTokenRequest(refresh_token=None)

    with pytest.raises(HTTPException) as exc:
        auth.refresh.__wrapped__(
            request=request,
            response=_FakeResponse(),
            payload=payload,
            db=_NoopDB(),
            clinic=_fake_clinic(),
        )
    assert exc.value.status_code == 400


def test_refresh_prefers_body_over_cookie_when_both_present(monkeypatch):
    """Client explicitly sending a token in the body takes priority."""
    request = _fake_request(cookies={settings.COOKIE_NAME_REFRESH: "cookie-rt"})
    payload = RefreshTokenRequest(refresh_token="body-rt")

    captured = {}

    def _fake_decode(token):
        captured["token"] = token
        # Short-circuit the rest of the flow by raising a recognizable error.
        raise HTTPException(status_code=401, detail="stop")

    monkeypatch.setattr(auth, "decode_refresh_token", _fake_decode)

    with pytest.raises(HTTPException):
        auth.refresh.__wrapped__(
            request=request,
            response=_FakeResponse(),
            payload=payload,
            db=_NoopDB(),
            clinic=_fake_clinic(),
        )

    assert captured["token"] == "body-rt"
