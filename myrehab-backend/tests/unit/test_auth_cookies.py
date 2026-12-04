"""Unit tests for the auth cookie + CSRF helpers."""

from app.core.auth_cookies import (
    LEGACY_ACCESS_COOKIE_NAME,
    REFRESH_COOKIE_PATH,
    clear_auth_cookies,
    issue_csrf_token,
    set_access_cookie,
    set_refresh_cookie,
    verify_csrf_token,
    _sign_csrf,
)
from app.core.config import settings


class _FakeResponse:
    """Minimal stand-in that records set_cookie / delete_cookie calls."""

    def __init__(self):
        self.set_calls: list[dict] = []
        self.delete_calls: list[dict] = []

    def set_cookie(self, **kwargs):
        self.set_calls.append(kwargs)

    def delete_cookie(self, **kwargs):
        self.delete_calls.append(kwargs)


# ---------------------------------------------------------------------------
# set_access_cookie
# ---------------------------------------------------------------------------


def test_set_access_cookie_writes_both_new_and_legacy_names():
    resp = _FakeResponse()
    set_access_cookie(resp, "atk")
    names = {c["key"] for c in resp.set_calls}
    assert settings.COOKIE_NAME_ACCESS in names
    assert LEGACY_ACCESS_COOKIE_NAME in names


def test_set_access_cookie_is_httponly_and_path_root():
    resp = _FakeResponse()
    set_access_cookie(resp, "atk")
    for call in resp.set_calls:
        assert call["httponly"] is True
        assert call["path"] == "/"
        assert call["value"] == "atk"


def test_set_access_cookie_max_age_matches_configured_token_lifetime(monkeypatch):
    monkeypatch.setattr(settings, "ACCESS_TOKEN_EXPIRE_MINUTES", 1440)
    resp = _FakeResponse()

    set_access_cookie(resp, "atk")

    assert {call["max_age"] for call in resp.set_calls} == {86_400}


# ---------------------------------------------------------------------------
# set_refresh_cookie
# ---------------------------------------------------------------------------


def test_set_refresh_cookie_scoped_to_auth_path():
    resp = _FakeResponse()
    set_refresh_cookie(resp, "rtk")
    assert len(resp.set_calls) == 1
    call = resp.set_calls[0]
    assert call["key"] == settings.COOKIE_NAME_REFRESH
    assert call["path"] == REFRESH_COOKIE_PATH
    assert call["httponly"] is True
    assert call["value"] == "rtk"
    # 30 days in seconds
    assert call["max_age"] == 30 * 24 * 60 * 60


# ---------------------------------------------------------------------------
# clear_auth_cookies
# ---------------------------------------------------------------------------


def test_clear_auth_cookies_removes_all_four_names():
    resp = _FakeResponse()
    clear_auth_cookies(resp)
    names = [c["key"] for c in resp.delete_calls]
    assert settings.COOKIE_NAME_ACCESS in names
    assert LEGACY_ACCESS_COOKIE_NAME in names
    assert settings.COOKIE_NAME_REFRESH in names
    assert settings.CSRF_COOKIE_NAME in names


def test_clear_auth_cookies_scoped_refresh_path():
    resp = _FakeResponse()
    clear_auth_cookies(resp)
    refresh_call = next(c for c in resp.delete_calls if c["key"] == settings.COOKIE_NAME_REFRESH)
    assert refresh_call["path"] == REFRESH_COOKIE_PATH


# ---------------------------------------------------------------------------
# CSRF
# ---------------------------------------------------------------------------


def test_issue_csrf_sets_non_httponly_readable_cookie():
    resp = _FakeResponse()
    token = issue_csrf_token(resp)
    assert token
    call = resp.set_calls[0]
    assert call["key"] == settings.CSRF_COOKIE_NAME
    assert call["httponly"] is False  # JS must be able to read it
    assert call["value"] == token


def test_issue_csrf_token_is_signed_and_verifiable():
    resp = _FakeResponse()
    token = issue_csrf_token(resp)
    # The same value must verify against itself as cookie AND header.
    assert verify_csrf_token(token, token) is True


def test_verify_csrf_rejects_mismatched_cookie_and_header():
    resp = _FakeResponse()
    token = issue_csrf_token(resp)
    assert verify_csrf_token(token, token + "extra") is False


def test_verify_csrf_rejects_tampered_signature():
    signed = _sign_csrf("payload")
    # Flip the last byte of the signature.
    tampered = signed[:-1] + ("0" if signed[-1] != "0" else "1")
    assert verify_csrf_token(tampered, tampered) is False


def test_verify_csrf_rejects_empty_inputs():
    assert verify_csrf_token(None, "x") is False
    assert verify_csrf_token("x", None) is False
    assert verify_csrf_token("", "") is False


def test_verify_csrf_rejects_unsigned_value():
    assert verify_csrf_token("raw-value-no-sig", "raw-value-no-sig") is False
