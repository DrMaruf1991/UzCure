"""Production safety guard (P0-10) -- unsafe runtime config must fail-fast.

When ENVIRONMENT=production the app must refuse to start if any cross-field
runtime invariant is unsafe (DEBUG on, CSRF off, insecure cookies, OTP echo on,
rate limiting off, wildcard CORS, over-long access-token TTL). Outside production
the guard is inert. Mirrors the construction pattern of test_config_db_sslmode.py
(clear the environ, reload the module so each Settings() sees fresh values).
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from importlib import reload
from unittest.mock import patch

import pytest


def _reload_settings():
    import app.core.config as cfg

    reload(cfg)
    return cfg.Settings()


# `reload(cfg)` repoints `app.core.config.settings` at a Settings() built from
# this file's synthetic `clear=True` environment (CRON_SECRET="z"*32), and a
# module first imported afterwards (app/bootstrap/mobile_health.py, via
# test_cors_progress_clock.py) would keep it (RC-41). tests/conftest.py's
# `_app_config_keeps_its_objects_across_tests` puts the module's original
# objects back after every test; a second reload here only minted new ones.


_CLASS_FOR_LABEL = {
    "production": "production",
    "staging": "staging",
    "development": "local",
    "test": "test",
    "testing": "test",
}


def _base_env(env: str = "production", **overrides) -> dict:
    """A fully production-SAFE environment. Tests flip ONE value unsafe so the
    production guard is the thing under test. DB_SSLMODE is strong so the
    per-field SSL validator passes and does not mask the guard."""
    base = {
        # `clear=True` below wipes the whole environ, including the
        # MYREHAB_ENV_FILE="" that conftest.py sets -- which would let
        # app/core/config.py fall back to its ".env" default and read the
        # developer's file straight back in. A controlled environment has to
        # state that it reads no env file, or it is not controlled (RC-40).
        "MYREHAB_ENV_FILE": "",
        "ENVIRONMENT": env,
        # S1/ENV-1: strictness follows the declared DEPLOYMENT_CLASS, never the label.
        "DEPLOYMENT_CLASS": _CLASS_FOR_LABEL[env],
        "DB_SSLMODE": "require",
        "DATABASE_URL": "postgresql://user:realsecret@db:5432/myrehab",
        "SECRET_KEY": "x" * 64,
        "ENCRYPTION_KEY_V1": "uEPwL_8aFs-ePF2t1J3Vd_aaXt2VrIIWlbJtP1Wbu5o=",
        "BLIND_INDEX_KEY_V1": "sUsCoDPYM7DguGCD4YwuwdxuUH8kryZx2hknOY70XcY=",
        "MYREHAB_SIGNING_KEY_V1": "y" * 64,
        "CRON_SECRET": "z" * 32,
        "ARTIFACT_SIGNING_KEY": "a" * 40,
        "ANTHROPIC_API_KEY": "sk-ant-test-fixture-not-real",
    }
    base.update({k: str(v) for k, v in overrides.items()})
    return base


def test_production_safe_defaults_construct_ok():
    with patch.dict(os.environ, _base_env(), clear=True):
        s = _reload_settings()
        assert s.is_production
        assert s.DEBUG is False


# (env override, substring the error must name)
_UNSAFE_CASES = [
    ({"DEBUG": "true"}, "DEBUG"),
    ({"MYREHAB_CSRF_ENABLED": "false"}, "MYREHAB_CSRF_ENABLED"),
    ({"COOKIE_SECURE": "false"}, "COOKIE_SECURE"),
    ({"OTP_ECHO_ENABLED": "true"}, "OTP_ECHO_ENABLED"),
    ({"OTP_DEV_BYPASS_ENABLED": "true"}, "OTP_DEV_BYPASS_ENABLED"),
    ({"DISABLE_RATE_LIMIT": "1"}, "DISABLE_RATE_LIMIT"),
    ({"RATE_LIMIT_ENABLED": "0"}, "RATE_LIMIT_ENABLED"),
    ({"CORS_ORIGINS": "*"}, "CORS_ORIGINS"),
    ({"CORS_ALLOW_ORIGIN_REGEX": ".*"}, "CORS_ALLOW_ORIGIN_REGEX"),
    ({"ACCESS_TOKEN_EXPIRE_MINUTES": "10000"}, "ACCESS_TOKEN_EXPIRE_MINUTES"),
    ({"ACCESS_TOKEN_EXPIRE_MINUTES": "0"}, "ACCESS_TOKEN_EXPIRE_MINUTES"),
]


@pytest.mark.parametrize("override,needle", _UNSAFE_CASES)
def test_each_unsafe_value_rejected_in_production(override, needle):
    with patch.dict(os.environ, _base_env(**override), clear=True):
        with pytest.raises(Exception) as exc:
            _reload_settings()
        msg = str(exc.value)
        assert "production" in msg
        assert needle in msg


def test_all_violations_reported_at_once():
    env = _base_env(DEBUG="true", OTP_ECHO_ENABLED="true", COOKIE_SECURE="false")
    with patch.dict(os.environ, env, clear=True):
        with pytest.raises(Exception) as exc:
            _reload_settings()
        msg = str(exc.value)
        # Single aggregated message names every violation -> one-pass fix.
        assert "DEBUG" in msg
        assert "OTP_ECHO_ENABLED" in msg
        assert "COOKIE_SECURE" in msg


@pytest.mark.parametrize("env_name", ["development", "test", "testing"])
def test_guard_inert_outside_production(env_name):
    # Even a pile of unsafe values must construct fine outside a real deployment.
    # REWRITTEN (S1/ENV-1, 2026-10-11): "staging" was in this list - the guard was
    # pinned inert on staging, the deployment that runs real patients' data
    # (staging-probes/S1-engine/before.txt). Staging is a real deployment now and
    # is checked as production is (test_the_guard_holds_on_staging).
    env = _base_env(
        env=env_name,
        DEBUG="true",
        MYREHAB_CSRF_ENABLED="false",
        COOKIE_SECURE="false",
        OTP_ECHO_ENABLED="true",
        DISABLE_RATE_LIMIT="1",
        CORS_ORIGINS="*",
        DB_SSLMODE="disable",
    )
    with patch.dict(os.environ, env, clear=True):
        s = _reload_settings()
        assert s.ENVIRONMENT == env_name


def test_access_token_ttl_boundary_accepts_24h():
    with patch.dict(os.environ, _base_env(ACCESS_TOKEN_EXPIRE_MINUTES="1440"), clear=True):
        s = _reload_settings()
        assert s.ACCESS_TOKEN_EXPIRE_MINUTES == 1440


def test_access_token_ttl_just_over_ceiling_rejected():
    with patch.dict(os.environ, _base_env(ACCESS_TOKEN_EXPIRE_MINUTES="1441"), clear=True):
        with pytest.raises(Exception) as exc:
            _reload_settings()
        assert "ACCESS_TOKEN_EXPIRE_MINUTES" in str(exc.value)


def test_empty_rate_limit_enabled_is_auto_on_ok():
    # Empty string = auto (on in production) -> must NOT trip the guard.
    with patch.dict(os.environ, _base_env(RATE_LIMIT_ENABLED=""), clear=True):
        s = _reload_settings()
        assert s.RATE_LIMIT_ENABLED == ""


def test_legacy_untyped_token_cutoff_within_one_lifetime_is_allowed():
    cutoff = (datetime.now(timezone.utc) + timedelta(minutes=20)).isoformat()
    with patch.dict(
        os.environ,
        _base_env(
            ACCESS_TOKEN_EXPIRE_MINUTES="30",
            LEGACY_UNTYPED_ACCESS_TOKENS_UNTIL=cutoff,
        ),
        clear=True,
    ):
        s = _reload_settings()
        assert s.LEGACY_UNTYPED_ACCESS_TOKENS_UNTIL is not None


def test_legacy_untyped_token_cutoff_beyond_one_lifetime_is_rejected():
    cutoff = (datetime.now(timezone.utc) + timedelta(minutes=60)).isoformat()
    with patch.dict(
        os.environ,
        _base_env(
            ACCESS_TOKEN_EXPIRE_MINUTES="30",
            LEGACY_UNTYPED_ACCESS_TOKENS_UNTIL=cutoff,
        ),
        clear=True,
    ):
        with pytest.raises(Exception) as exc:
            _reload_settings()
        assert "LEGACY_UNTYPED_ACCESS_TOKENS_UNTIL" in str(exc.value)


def test_the_guard_holds_on_staging():
    """S1/ENV-1: staging (DEPLOYMENT_CLASS=staging) refuses the unsafe values production refuses."""
    env = _base_env(env="staging", DEBUG="true", OTP_ECHO_ENABLED="true")
    with patch.dict(os.environ, env, clear=True):
        with pytest.raises(Exception) as exc:
            _reload_settings()
        assert "DEBUG" in str(exc.value) and "OTP_ECHO_ENABLED" in str(exc.value)
