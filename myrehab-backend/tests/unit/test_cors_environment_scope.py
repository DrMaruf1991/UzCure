"""Credentialed CORS is scoped to the environment the API runs in.

Defect (backend-o6-prod-cors-loopback-credentials): the built-in allow-origin
regex granted ``Access-Control-Allow-Origin`` + ``Allow-Credentials`` to every
``http://localhost:*`` / ``http://127.0.0.1:*`` origin in EVERY environment,
and ``build_allow_origin_regex`` OR'd it into any operator regex so production
could not remove it. A page served from any loopback port in a user's browser
could then use and read a production session.

Contract pinned here:
- development / test: loopback origins on any port are allowed (local web
  preview 127.0.0.1:3102, agent previews 127.0.0.1:3201-3206);
- every other environment (production, staging, unset): no loopback origin is
  ever allowed -- not by the built-in default, not by CORS_ORIGINS, not by an
  operator CORS_ALLOW_ORIGIN_REGEX -- and origins on shared third-party hosting
  (*.azurestaticapps.net, *.onrender.com) are allowed only when listed exactly
  in CORS_ORIGINS; the project's own domain (uzcure.com and its subdomains)
  stays allowed.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


_CLASS_FOR_LABEL = {"production": "production", "staging": "staging", "development": "local", "test": "test"}


def _mobile_client(monkeypatch, environment: str, **env: str) -> TestClient:
    from app.bootstrap.mobile_app import _add_mobile_middleware

    monkeypatch.setenv("ENVIRONMENT", environment)
    # S1: the loopback decision is the declared class's; each label case declares the class
    # that deployment runs with (staging/production real, development a local machine).
    monkeypatch.setenv("DEPLOYMENT_CLASS", _CLASS_FOR_LABEL[environment.lower()])
    for name in ("CORS_ORIGINS", "CORS_ALLOW_ORIGIN_REGEX"):
        if name in env:
            monkeypatch.setenv(name, env[name])
        else:
            monkeypatch.delenv(name, raising=False)
    app = FastAPI()

    @app.get("/api/auth/me")
    def _me() -> dict:
        return {"full_name": "probe"}

    _add_mobile_middleware(app)
    return TestClient(app)


def _preflight(client: TestClient, origin: str):
    return client.options(
        "/api/auth/me",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "x-csrf-token",
        },
    )


LOOPBACK_ORIGINS = [
    "http://127.0.0.1:1234",
    "http://127.0.0.1:3206",
    "http://localhost:5173",
    "http://localhost:3000",  # in the old built-in CORS_ORIGINS default
    "https://localhost",
    "http://127.1.2.3:8080",
    "http://[::1]:3000",
    "http://app.localhost:3000",
]


@pytest.mark.parametrize("environment", ["production", "staging", "PRODUCTION"])
@pytest.mark.parametrize("origin", LOOPBACK_ORIGINS)
def test_non_development_api_grants_no_loopback_origin(monkeypatch, environment, origin):
    client = _mobile_client(monkeypatch, environment)

    preflight = _preflight(client, origin)
    simple = client.get("/api/auth/me", headers={"Origin": origin})

    assert "access-control-allow-origin" not in preflight.headers
    assert "access-control-allow-origin" not in simple.headers


@pytest.mark.parametrize("origin", ["http://127.0.0.1:1234", "http://localhost:5173"])
def test_production_operator_settings_cannot_reopen_loopback(monkeypatch, origin):
    client = _mobile_client(
        monkeypatch,
        "production",
        CORS_ORIGINS=f"https://uzcure.com,{origin}",
        CORS_ALLOW_ORIGIN_REGEX=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$|^https://ops\.example\.org$",
    )

    assert "access-control-allow-origin" not in _preflight(client, origin).headers
    # The non-loopback parts of the same operator settings still apply.
    for allowed in ("https://uzcure.com", "https://ops.example.org"):
        response = _preflight(client, allowed)
        assert response.headers.get("access-control-allow-origin") == allowed
        assert response.headers.get("access-control-allow-credentials") == "true"


@pytest.mark.parametrize(
    "origin",
    ["https://attacker.azurestaticapps.net", "https://myrehab-frontend-attacker.onrender.com"],
)
def test_production_shared_hosting_needs_an_exact_listing(monkeypatch, origin):
    unlisted = _mobile_client(monkeypatch, "production", CORS_ORIGINS="https://uzcure.com")
    assert "access-control-allow-origin" not in _preflight(unlisted, origin).headers

    listed = _mobile_client(monkeypatch, "production", CORS_ORIGINS=f"https://uzcure.com,{origin}")
    assert _preflight(listed, origin).headers.get("access-control-allow-origin") == origin


@pytest.mark.parametrize(
    "origin", ["https://uzcure.com", "https://www.uzcure.com", "https://staging.uzcure.com"]
)
def test_production_keeps_the_project_domain_with_credentials(monkeypatch, origin):
    client = _mobile_client(monkeypatch, "production")

    response = _preflight(client, origin)

    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == origin
    assert response.headers.get("access-control-allow-credentials") == "true"
    assert (
        "access-control-allow-origin"
        not in _preflight(client, "https://uzcure.com.evil.com").headers
    )


@pytest.mark.parametrize(
    "origin",
    ["http://127.0.0.1:3102", "http://localhost:3102"]
    + [f"http://127.0.0.1:{port}" for port in range(3201, 3207)],
)
@pytest.mark.parametrize("environment", ["development", "test"])
def test_local_development_stack_keeps_credentialed_loopback(monkeypatch, environment, origin):
    # D:\UzCureWork\backend-env\local.env: ENVIRONMENT=development,
    # CORS_ORIGINS=http://127.0.0.1:3102,http://localhost:3102. Agent previews on
    # 3201-3206 are not listed and rely on the development loopback rule.
    client = _mobile_client(
        monkeypatch,
        environment,
        CORS_ORIGINS="http://127.0.0.1:3102,http://localhost:3102",
    )

    preflight = _preflight(client, origin)
    read = client.get("/api/auth/me", headers={"Origin": origin}, cookies={"mr_at": "x"})

    assert preflight.status_code == 200
    assert preflight.headers.get("access-control-allow-origin") == origin
    assert preflight.headers.get("access-control-allow-credentials") == "true"
    assert read.headers.get("access-control-allow-origin") == origin
    assert read.headers.get("access-control-allow-credentials") == "true"
    assert "access-control-allow-origin" not in _preflight(client, "https://evil.example").headers


def test_web_and_mobile_apps_apply_the_same_environment_policy(monkeypatch):
    """app.main builds CORS at import; it must use the shared policy, not its own copy."""
    import os

    from app.core.cors import cors_policy
    from app.main import app as web_app

    (web_cors,) = [m for m in web_app.user_middleware if m.cls.__name__ == "CORSMiddleware"]
    origins, regex = cors_policy(
        os.getenv("ENVIRONMENT"), os.getenv("CORS_ORIGINS"), os.getenv("CORS_ALLOW_ORIGIN_REGEX")
    )
    assert web_cors.kwargs["allow_origins"] == origins
    assert web_cors.kwargs["allow_origin_regex"] == regex
