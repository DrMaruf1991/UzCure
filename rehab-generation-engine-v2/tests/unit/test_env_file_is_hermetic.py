"""Importing a module must not mutate os.environ from an untracked file (RC-40).

REPRODUCED 2026-08-31: ten tests in tests/unit failed on a developer machine
and passed in CI. The difference was a file that is not in version control.

The chain, traced end to end:

  1. tests/unit/test_config_production_guard.py builds a deliberately
     production-SAFE environment and calls
     `patch.dict(os.environ, ..., clear=True)` so Settings sees only that.
  2. Its helper then calls `reload(app.core.config)`.
  3. app/core/config.py ran a bare `load_dotenv()` at MODULE SCOPE, so the
     reload re-executed it and repopulated os.environ from the developer's
     .env -- AFTER the clear. DEBUG=true, COOKIE_SECURE=false and
     OTP_ECHO_ENABLED=true came back.
  4. The production safety guard then correctly rejected that config, and the
     test that expected a clean construction failed.

The symptom appeared in the config tests. The cause was an import side effect
two modules away: app/core/otp_service.py:15 held a SECOND bare `load_dotenv()`
that no control could reach, and fixing only config.py left the tests red.

Fix: the file is read in exactly ONE controlled place, and its path comes from
MYREHAB_ENV_FILE so it survives `reload()`. These tests keep it that way.
"""

from __future__ import annotations

import pathlib
import re

import pytest


APP_ROOT = pathlib.Path("app")

# The single place allowed to read the env file, under MYREHAB_ENV_FILE control.
_SANCTIONED = {pathlib.Path("app/core/config.py")}

_CALL = re.compile(r"^\s*load_dotenv\s*\(", re.MULTILINE)


def _python_sources() -> list[pathlib.Path]:
    return [p for p in APP_ROOT.rglob("*.py") if p.is_file()]


def test_only_one_module_loads_the_env_file() -> None:
    """A second loader is unreachable by any control and re-breaks the class.

    This is not styling: app/core/otp_service.py:15 was exactly that, and it
    kept ten tests failing after config.py had already been fixed.
    """
    offenders = sorted(
        str(path)
        for path in _python_sources()
        if pathlib.Path(*path.parts) not in _SANCTIONED and _CALL.search(
            path.read_text(encoding="utf-8", errors="replace")
        )
    )
    assert offenders == [], (
        "load_dotenv() must only be called by app/core/config.py, which honours "
        f"MYREHAB_ENV_FILE. Uncontrolled callers found: {offenders}"
    )


def test_the_env_file_path_is_configurable_not_hardcoded() -> None:
    """It must be read from the environment on EVERY import.

    A value captured once would not survive `reload()`, which is the exact
    operation the config tests use.
    """
    source = pathlib.Path("app/core/config.py").read_text(encoding="utf-8")
    assert 'os.getenv("MYREHAB_ENV_FILE"' in source
    # pydantic reads the file through its own channel; it must use the same
    # resolved value, not a second hardcoded literal.
    assert "env_file=ENV_FILE," in source
    assert 'env_file=".env"' not in source


def test_tests_run_with_the_env_file_disabled() -> None:
    """conftest.py must neutralise it for the whole suite."""
    import os

    assert os.environ.get("MYREHAB_ENV_FILE") == ""

    import app.core.config as cfg

    assert cfg.ENV_FILE is None, (
        "the test process resolved an env file; the suite is not hermetic"
    )


def test_a_cleared_environment_still_reads_no_env_file() -> None:
    """The regression that survived the first fix.

    `clear=True` wipes MYREHAB_ENV_FILE itself, so config.py falls back to its
    ".env" default and reads the developer's file straight back in. Any helper
    that clears the environment must restate the control.
    """
    import os
    from importlib import reload
    from unittest.mock import patch

    import app.core.config as cfg

    # Reloading config.py executes `settings = get_settings()` at module scope,
    # so the cleared environment still has to satisfy the required fields --
    # with distinct values, per the RC-39 distinctness guard.
    controlled = {
        "MYREHAB_ENV_FILE": "",
        "ENVIRONMENT": "test",
        "DEPLOYMENT_CLASS": "test",  # S1/ENV-1: every process declares its class
        "SECRET_KEY": "a" * 64,
        "DATABASE_URL": "postgresql://u:p@localhost/db",
        "ENCRYPTION_KEY_V1": "I1481cUgUuhB3wWew0a8edZ3SfGXNcpZDhcZPj_ir18=",
        "BLIND_INDEX_KEY_V1": "sUsCoDPYM7DguGCD4YwuwdxuUH8kryZx2hknOY70XcY=",
        "MYREHAB_SIGNING_KEY_V1": "b" * 64,
        "CRON_SECRET": "c" * 32,
        "ANTHROPIC_API_KEY": "sk-ant-test-fixture-not-real",
    }

    with patch.dict(os.environ, controlled, clear=True):
        reload(cfg)
        assert cfg.ENV_FILE is None
        # The clear must not have been undone by an import side effect: these
        # come from the developer's .env and are absent from `controlled`.
        assert os.environ.get("DEBUG") != "true"
        assert os.environ.get("OTP_ECHO_ENABLED") != "true"
    # No restorative reload: it minted a second `get_settings` that llm_factory,
    # already imported, never saw. tests/conftest.py puts the originals back.
