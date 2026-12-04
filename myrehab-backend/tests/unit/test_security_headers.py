"""
Tests for SecurityHeadersMiddleware.

Verifies that all OWASP/HIPAA-required security headers are present
and contain correct values on every response.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.middleware.security_headers import SecurityHeadersMiddleware


@pytest.fixture(scope="module")
def client():
    app = FastAPI()
    app.add_middleware(SecurityHeadersMiddleware)

    @app.get("/ping")
    def ping():
        return {"ok": True}

    @app.get("/api/auth/session-context")
    def session_context():
        return {"authenticated": True}

    return TestClient(app)


def test_csp_header_present(client):
    resp = client.get("/ping")
    assert "Content-Security-Policy" in resp.headers


def test_csp_contains_default_src_self(client):
    csp = client.get("/ping").headers["Content-Security-Policy"]
    assert "default-src 'self'" in csp


def test_csp_frame_ancestors_none(client):
    """frame-ancestors 'none' — clickjacking qo'shimcha himoya."""
    csp = client.get("/ping").headers["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in csp


def test_x_frame_options_deny(client):
    resp = client.get("/ping")
    assert resp.headers.get("X-Frame-Options") == "DENY"


def test_x_content_type_options_nosniff(client):
    resp = client.get("/ping")
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"


def test_hsts_header_present(client):
    hsts = client.get("/ping").headers.get("Strict-Transport-Security", "")
    assert "max-age=" in hsts


def test_hsts_includes_subdomains(client):
    hsts = client.get("/ping").headers.get("Strict-Transport-Security", "")
    assert "includeSubDomains" in hsts


def test_hsts_max_age_one_year(client):
    hsts = client.get("/ping").headers.get("Strict-Transport-Security", "")
    assert "max-age=31536000" in hsts


def test_referrer_policy_strict_origin(client):
    resp = client.get("/ping")
    assert resp.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"


def test_permissions_policy_camera_same_origin(client):
    """Zoom Video SDK — camera same-origin ishlashga ruxsat."""
    pp = client.get("/ping").headers.get("Permissions-Policy", "")
    assert "camera=(self)" in pp


def test_permissions_policy_microphone_same_origin(client):
    """Zoom Video SDK — microphone same-origin ishlashga ruxsat."""
    pp = client.get("/ping").headers.get("Permissions-Policy", "")
    assert "microphone=(self)" in pp


def test_permissions_policy_geolocation_disabled(client):
    pp = client.get("/ping").headers.get("Permissions-Policy", "")
    assert "geolocation=()" in pp


def test_permissions_policy_display_capture_same_origin(client):
    """Zoom screen sharing — display-capture same-origin."""
    pp = client.get("/ping").headers.get("Permissions-Policy", "")
    assert "display-capture=(self)" in pp


def test_headers_present_on_all_responses(client):
    """Har qanday endpoint uchun headerlar mavjud."""
    required = [
        "Content-Security-Policy",
        "X-Frame-Options",
        "X-Content-Type-Options",
        "Strict-Transport-Security",
        "Referrer-Policy",
        "Permissions-Policy",
    ]
    resp = client.get("/ping")
    for header in required:
        assert header in resp.headers, f"Missing header: {header}"


def test_session_context_is_never_cacheable_and_varies_by_identity(client):
    resp = client.get("/api/auth/session-context")
    assert resp.headers["Cache-Control"] == "private, no-store, max-age=0, must-revalidate"
    assert resp.headers["Pragma"] == "no-cache"
    assert resp.headers["Expires"] == "0"
    vary = {part.strip().lower() for part in resp.headers["Vary"].split(",")}
    assert {"cookie", "authorization", "x-clinic-slug", "host"} <= vary
