"""API docs disclosure gate — production must not serve the OpenAPI schema/UI.

Root cause guarded against: the FastAPI app registered a custom `/docs` route
unconditionally and left `openapi_url`/`redoc_url` at their defaults, so
`/openapi.json` (the full endpoint+schema map, including admin/internal/cron
routes), `/redoc`, and `/docs` were served in production — an unnecessary
attacker aid on a clinical PHI API (OWASP API8/API9).

The app now disables all three when ENVIRONMENT=production. This test boots the
app module in a fresh interpreter with a production config and asserts the docs
surface is gone. A separate process is required because the app object and the
`_is_production` gate are evaluated once at import time.
"""

import os

import pytest
import subprocess
import sys
from pathlib import Path

from cryptography.fernet import Fernet

_BACKEND = Path(__file__).resolve().parents[2]

_PROBE = (
    "import app.main as m;"
    "paths={getattr(r,'path',None) for r in m.app.routes};"
    "assert m.app.openapi_url is None, 'openapi_url served';"
    "assert m.app.redoc_url is None, 'redoc served';"
    "assert '/docs' not in paths, '/docs served';"
    "print('OK')"
)


def _base_env() -> dict:
    # Minimal explicit env (NOT inherited) so test-harness vars can't perturb the
    # production Settings validation.
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        # A controlled env dict is not enough on its own: the child runs with
        # cwd=_BACKEND, which is the directory holding the developer's .env, and
        # app/core/config.py reads that FILE independently of what is inherited
        # here. Without this the probe picks up DEBUG=true / COOKIE_SECURE=false
        # from it and the production guard (correctly) refuses to start, so the
        # test fails on a developer machine and passes in CI (RC-40).
        "MYREHAB_ENV_FILE": "",
        "ENVIRONMENT": "production",
        # Valid-but-offline prod config (import builds the app; it does not connect).
        "DATABASE_URL": "postgresql://svc:Db_R3al_Secret_9921@db.internal:5432/myrehab",  # pragma: allowlist secret
        "DB_SSLMODE": "require",
        "SECRET_KEY": "a" * 48,
        "MYREHAB_SIGNING_KEY_V1": "b" * 48,
        "CRON_SECRET": "c" * 24,
        "ENCRYPTION_KEY_V1": Fernet.generate_key().decode(),
        "BLIND_INDEX_KEY_V1": Fernet.generate_key().decode(),
        "ANTHROPIC_API_KEY": "sk-ant-test",
        "PLAN_V2_MODEL": "claude-sonnet-4-6",
        "CORS_ORIGINS": "https://app.example.com",
        # Required on Windows: without it the child interpreter cannot initialise
        # Winsock, so `import _overlapped` (pulled in by asyncio) dies with
        # OSError [WinError 10106] before the probe ever runs. Absent on POSIX,
        # where .get() yields "" and the key is harmless. Keep it — dropping it
        # makes this test pass only on Linux CI and fail on every Windows box.
        # (Listed last deliberately: it is environment plumbing, not app config.)
        "SystemRoot": os.environ.get("SystemRoot", ""),
        "ARTIFACT_SIGNING_KEY": "d" * 48,
    }
    return env


def _probe(env: dict, probe: str = _PROBE) -> None:
    result = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=str(_BACKEND),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, f"stdout={result.stdout}\nstderr={result.stderr[-2000:]}"
    assert "OK" in result.stdout


def test_openapi_docs_redoc_disabled_in_production():
    _probe(_base_env())


# External audit 2026-10-10: api-staging served /docs, /redoc and /openapi.json
# (678 paths incl. /api/scheduler/cron/*) because the gate was "not production"
# and staging runs ENVIRONMENT=development. Docs are now off in every deployed
# environment; a real deployment refuses even the explicit opt-in.
@pytest.mark.parametrize(
    "overrides",
    [
        {"ENVIRONMENT": "staging"},
        {"ENVIRONMENT": "development"},
        {"ENVIRONMENT": "staging", "DEPLOYMENT_CLASS": "staging"},
        {"ENVIRONMENT": "development", "DEPLOYMENT_CLASS": "staging", "API_DOCS_ENABLED": "true"},
        {"ENVIRONMENT": "production", "API_DOCS_ENABLED": "true"},
    ],
    ids=["staging", "development-label", "staging-class", "staging-class-opt-in", "production-opt-in"],
)
def test_docs_disabled_in_every_deployed_environment(overrides):
    _probe({**_base_env(), **overrides})


def test_docs_gate_is_on_only_for_test_local_or_explicit_opt_in():
    import app.main as m

    from unittest import mock

    cases = [
        ({"ENVIRONMENT": "test"}, True),
        ({"ENVIRONMENT": "local"}, True),
        ({"ENVIRONMENT": "development"}, False),
        ({"ENVIRONMENT": "development", "API_DOCS_ENABLED": "true"}, True),
        ({"ENVIRONMENT": "development", "API_DOCS_ENABLED": "true", "DEPLOYMENT_CLASS": "staging"}, False),
    ]
    for env, expected in cases:
        clean = {k: v for k, v in os.environ.items() if k not in ("API_DOCS_ENABLED", "DEPLOYMENT_CLASS")}
        with mock.patch.dict(os.environ, {**clean, **env}, clear=True), mock.patch.object(m, "_is_production", False):
            assert m._api_docs_enabled() is expected, env
