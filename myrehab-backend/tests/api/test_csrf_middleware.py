"""Integration tests for CsrfMiddleware.

Verifies end-to-end that cookie-authed POSTs without a matching CSRF
token are rejected with 403, while Bearer callers, safe methods, and
exempt paths pass through unchanged.
"""

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.core.auth_cookies import issue_csrf_token
from app.core.config import settings
from app.middleware.csrf import CsrfMiddleware


def _build_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(CsrfMiddleware)

    @app.get("/api/ping")
    def ping():
        return {"ok": True}

    @app.post("/api/echo")
    def echo():
        return {"ok": True}

    @app.post("/api/auth/login")
    def login():
        return {"ok": True}

    @app.post("/api/auth/password/{step}")
    def password_reset_step(step: str):
        return {"ok": True, "step": step}

    return app


def _mint_csrf(client: TestClient) -> str:
    """Grab a signed CSRF token via the helper (bypasses needing a full login)."""

    # issue_csrf_token needs a Response, so fake one via a tiny endpoint.
    # Here we use the low-level helper directly + stash on the client cookie jar.
    class _R:
        def __init__(self):
            self.calls = []

        def set_cookie(self, **kwargs):
            self.calls.append(kwargs)

    r = _R()
    token = issue_csrf_token(r)
    client.cookies.set(settings.CSRF_COOKIE_NAME, token)
    return token


def test_get_is_never_csrf_checked():
    client = TestClient(_build_app())
    res = client.get("/api/ping")
    assert res.status_code == 200


def test_post_without_auth_cookie_is_not_csrf_checked():
    """Unauthenticated POST must not short-circuit with 403 — it should
    fall through so downstream auth handlers can emit their own 401.
    """
    client = TestClient(_build_app())
    res = client.post("/api/echo")
    assert res.status_code == 200  # no auth cookie -> middleware lets through


def test_post_with_bearer_header_bypasses_csrf():
    client = TestClient(_build_app())
    # Set an access cookie to exercise the cookie-auth branch AND a Bearer
    # header to prove Bearer takes priority (Bearer callers are CSRF-safe).
    client.cookies.set(settings.COOKIE_NAME_ACCESS, "fake")
    res = client.post("/api/echo", headers={"Authorization": "Bearer fake-token"})
    assert res.status_code == 200


def test_cookie_authed_post_without_csrf_is_rejected():
    client = TestClient(_build_app())
    client.cookies.set(settings.COOKIE_NAME_ACCESS, "fake-access-token")
    res = client.post("/api/echo")
    assert res.status_code == 403
    body = res.json()
    assert body["error"]["code"] == "CSRF_FAILED"


def test_cookie_authed_post_with_matching_csrf_passes():
    client = TestClient(_build_app())
    client.cookies.set(settings.COOKIE_NAME_ACCESS, "fake-access-token")
    token = _mint_csrf(client)
    res = client.post("/api/echo", headers={settings.CSRF_HEADER_NAME: token})
    assert res.status_code == 200


def test_cookie_authed_post_with_mismatched_csrf_is_rejected():
    client = TestClient(_build_app())
    client.cookies.set(settings.COOKIE_NAME_ACCESS, "fake-access-token")
    token = _mint_csrf(client)
    res = client.post("/api/echo", headers={settings.CSRF_HEADER_NAME: token + "tampered"})
    assert res.status_code == 403


def test_auth_login_path_is_exempt_from_csrf():
    """Login mints the first CSRF token; it can't require one on the way in."""
    client = TestClient(_build_app())
    client.cookies.set(settings.COOKIE_NAME_ACCESS, "fake-access-token")
    res = client.post("/api/auth/login")
    assert res.status_code == 200


@pytest.mark.parametrize("step", ["forgot", "verify", "reset"])
def test_password_reset_steps_are_exempt_from_csrf(step):
    """Signed-in users may also start recovery, before they have a usable CSRF token."""
    client = TestClient(_build_app())
    client.cookies.set(settings.COOKIE_NAME_ACCESS, "expired-or-stale-access-token")

    res = client.post(f"/api/auth/password/{step}")

    assert res.status_code == 200


def test_legacy_access_cookie_also_triggers_csrf_check():
    """Clients still using the legacy 'access_token' cookie are covered."""
    client = TestClient(_build_app())
    client.cookies.set("access_token", "legacy-fake-token")
    res = client.post("/api/echo")
    assert res.status_code == 403


def test_full_app_csrf_rejection_is_visible_to_allowed_frontend_origin():
    """A browser must receive the structured 403 instead of a CORS network error."""
    from app.main import app

    with TestClient(app) as client:
        client.cookies.set(settings.COOKIE_NAME_ACCESS, "fake-access-token")
        res = client.post("/api/patients", headers={"Origin": "https://uzcure.com"})

    assert res.status_code == 403
    assert res.json()["error"]["code"] == "CSRF_FAILED"
    assert res.headers.get("Access-Control-Allow-Origin") == "https://uzcure.com"
