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


def test_openapi_docs_redoc_disabled_in_production():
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
        # S1: the class decides production behaviour; the label alone decides nothing.
        "DEPLOYMENT_CLASS": "production",
        "ENVIRONMENT": "production",
        # Valid-but-offline prod config (import builds the app; it does not connect).
        "DATABASE_URL": "postgresql://svc:Db_R3al_Secret_9921@db.internal:5432/myrehab",  # pragma: allowlist secret
        "DB_SSLMODE": "require",
        "SECRET_KEY": "a" * 48,
        "MYREHAB_SIGNING_KEY_V1": "b" * 48,
        "CRON_SECRET": "c" * 24,
        # R8: production refuses to boot without a distinct plan-artifact signing key.
        "ARTIFACT_SIGNING_KEY": "d" * 64,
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
    }
    result = subprocess.run(
        [sys.executable, "-c", _PROBE],
        cwd=str(_BACKEND),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, f"stdout={result.stdout}\nstderr={result.stderr[-2000:]}"
    assert "OK" in result.stdout
