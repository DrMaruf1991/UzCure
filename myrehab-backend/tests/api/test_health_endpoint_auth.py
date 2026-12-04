"""SEC-005: detailed health endpoints must not leak infra internals to anonymous
callers, while liveness stays public and readiness stays a usable deploy gate.

Verified end-to-end through the real router with the real config.settings.CRON_SECRET.
"""

import os

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("SECRET_KEY", "this-is-a-32char-minimum-secret-key-xx")
os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/health_auth.db")
os.environ.setdefault("DB_SSLMODE", "disable")
os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-x")
from cryptography.fernet import Fernet
import base64

os.environ.setdefault("ENCRYPTION_KEY_V1", Fernet.generate_key().decode())
os.environ.setdefault("MYREHAB_SIGNING_KEY_V1", base64.urlsafe_b64encode(os.urandom(32)).decode())

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from fastapi.responses import JSONResponse
from starlette.requests import Request

from app.db.database import Base, engine
import app.models  # noqa: F401
from app.api.endpoints import health as health_ep
import app.core.config as config

TEST_PROBE_SECRET = "test-internal-probe-secret"

@pytest.fixture(autouse=True)
def force_probe_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CRON_SECRET", TEST_PROBE_SECRET)
    monkeypatch.setattr(config.settings, "CRON_SECRET", TEST_PROBE_SECRET)


def _buildable(t):
    for c in t.columns:
        if type(c.type).__name__ in ("ARRAY", "UUID", "JSONB", "INET", "TSVECTOR"):
            return False
    return True


@pytest.fixture(scope="module")
def client():
    for t in Base.metadata.sorted_tables:
        if _buildable(t):
            try:
                t.create(bind=engine, checkfirst=True)
            except Exception:
                pass
    app = FastAPI()
    app.include_router(health_ep.router)
    return TestClient(app)


# Read the probe secret at request time (NOT import time): pytest loads
# conftest.py first, which sets CRON_SECRET; capturing it at module import
# races with that ordering. config.settings.CRON_SECRET read inside the test always
# matches what the endpoint checks against.
def _hdr():
    return {"X-Internal-Probe": TEST_PROBE_SECRET}


BAD = {"X-Internal-Probe": "definitely-the-wrong-secret-value"}


def test_live_is_public_and_leaks_nothing(client):
    r = client.get("/health/live")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}  # no details whatsoever


def test_detailed_endpoints_forbidden_without_secret(client):
    for path in ("/health/db", "/health/redis", "/health/llm"):
        r = client.get(path)
        assert r.status_code == 403, f"{path} must be 403 without secret, got {r.status_code}"
        # and must not leak any infra detail in the body
        assert "details" not in r.json()


def test_detailed_endpoints_forbidden_with_wrong_secret(client):
    for path in ("/health/db", "/health/redis", "/health/llm"):
        assert client.get(path, headers=BAD).status_code == 403


def test_detailed_endpoints_allowed_with_secret(client):
    # With the secret, the endpoint runs (200 or 503 depending on subsystem, but
    # NOT 403) and exposes details.
    for path in ("/health/db", "/health/redis", "/health/llm"):
        r = client.get(path, headers=_hdr())
        assert r.status_code != 403, f"{path} must be reachable with secret"
        assert "details" in r.json(), f"{path} should expose details with secret"


def test_ready_is_public_gate_but_hides_details(client):
    # Anonymous: reachable (deploy gate), but NO details leaked.
    r = client.get("/health/ready")
    assert r.status_code in (200, 503)
    body = r.json()
    assert "status" in body and "latency_ms" in body
    assert "details" not in body, "readiness must not leak details to anonymous callers"


def test_ready_exposes_details_with_secret(client):
    r = client.get("/health/ready", headers=_hdr())
    assert r.status_code in (200, 503)
    assert "details" in r.json(), "readiness should expose details to internal probe"


def test_root_health_anonymous_uses_minimal_readiness_without_running_diagnostics(monkeypatch):
    """Anonymous Azure/uptime probes must not execute or receive diagnostics."""
    from app import main

    monkeypatch.setattr(health_ep, "_probe_authorized", lambda _probe: False)
    monkeypatch.setattr(health_ep, "_check_db", lambda: {"latency_ms": 1})

    def forbidden():
        raise AssertionError("anonymous /health executed an internal diagnostic")

    for name in (
        "_assignment_guard_condition",
        "_rls_condition",
        "_phi_at_rest_condition",
        "_sms_outbox_condition",
    ):
        monkeypatch.setattr(main, name, forbidden)

    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/health",
            "headers": [],
            "query_string": b"",
            "client": ("127.0.0.1", 12345),
            "server": ("testserver", 80),
            "scheme": "http",
            "root_path": "",
        }
    )
    body = main.health(request, None)
    assert body["status"] == "ok"
    assert body["service"] == "myrehab-backend"
    # Build identity is part of the anonymous contract: a deployment
    # attestation that cannot be read from the running process is inference,
    # not evidence (production served 7106821 while the ledger claimed
    # 3dca73c). `version` stays redacted — L-01 is about exploitable
    # dependency versions, not an opaque commit hash.
    assert "build" in body
    assert "version" not in body


def test_root_health_anonymous_returns_minimal_503_when_database_is_down(monkeypatch):
    import app.api.endpoints.health as health_ep
    import app.main as main

    monkeypatch.setattr(health_ep, "_probe_authorized", lambda _probe: False)
    monkeypatch.setattr(health_ep, "_check_db", lambda: (_ for _ in ()).throw(RuntimeError("db down")))

    response = main.health(None, None)
    assert response.status_code == 503
    import json

    payload = json.loads(response.body)
    assert payload["status"] == "error"
    assert payload["service"] == "myrehab-backend"
    # The build matters MOST when the deployment is broken: "which build is
    # failing?" is unanswerable if only healthy responses carry identity.
    assert "build" in payload
    assert "version" not in payload
