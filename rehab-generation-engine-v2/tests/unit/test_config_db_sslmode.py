"""DB_SSLMODE production validator — weak modes must fail-fast at startup."""
from __future__ import annotations

import os
from unittest.mock import patch

import pytest


def _reload_settings():
    # Import inside the helper so each call sees fresh environ values.
    from importlib import reload
    import app.core.config as cfg
    reload(cfg)
    return cfg.Settings()


def _base_env(env: str, sslmode: str) -> dict:
    return {
        # `clear=True` wipes conftest's MYREHAB_ENV_FILE="", which would let
        # app/core/config.py fall back to ".env" and read the developer's file
        # back in. A controlled environment must state it reads none (RC-40).
        "MYREHAB_ENV_FILE": "",
        "ENVIRONMENT": env,
        # S1/ENV-1: the SSL rule follows the declared class, not the label.
        "DEPLOYMENT_CLASS": {"production": "production", "staging": "staging"}.get(env, "local"),
        "DB_SSLMODE": sslmode,
        # Provide all other required prod secrets so the validator under test
        # is the one that fires.
        "SECRET_KEY": "x" * 64,
        "ENCRYPTION_KEY_V1": "uEPwL_8aFs-ePF2t1J3Vd_aaXt2VrIIWlbJtP1Wbu5o=",
        "BLIND_INDEX_KEY_V1": "sUsCoDPYM7DguGCD4YwuwdxuUH8kryZx2hknOY70XcY=",
        "ANTHROPIC_API_KEY": "sk-ant-test-fixture-not-real",
        "DATABASE_URL": "postgresql://user:realsecret@db:5432/myrehab",
        "MYREHAB_SIGNING_KEY_V1": "y" * 64,
        "CRON_SECRET": "z" * 32,
        "ARTIFACT_SIGNING_KEY": "a" * 40,
    }


def test_db_sslmode_prefer_rejected_in_production():
    with patch.dict(os.environ, _base_env("production", "prefer"), clear=True):
        with pytest.raises(Exception) as exc:
            _reload_settings()
        assert "DB_SSLMODE" in str(exc.value)


def test_db_sslmode_disable_rejected_in_production():
    with patch.dict(os.environ, _base_env("production", "disable"), clear=True):
        with pytest.raises(Exception) as exc:
            _reload_settings()
        assert "DB_SSLMODE" in str(exc.value)


def test_db_sslmode_require_accepted_in_production():
    with patch.dict(os.environ, _base_env("production", "require"), clear=True):
        settings = _reload_settings()
        assert settings.DB_SSLMODE == "require"


def test_db_sslmode_verify_full_accepted_in_production():
    with patch.dict(os.environ, _base_env("production", "verify-full"), clear=True):
        settings = _reload_settings()
        assert settings.DB_SSLMODE == "verify-full"


def test_db_sslmode_prefer_allowed_outside_production():
    with patch.dict(os.environ, _base_env("development", "prefer"), clear=True):
        settings = _reload_settings()
        assert settings.DB_SSLMODE == "prefer"
