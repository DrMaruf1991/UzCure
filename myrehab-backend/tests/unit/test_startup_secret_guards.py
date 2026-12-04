"""
P0 #3 — startup secret placeholder guards (audit requirement).
These validators must raise ValueError (wrapped in ValidationError)
on placeholder values so the server refuses to start with test/dev keys.
"""

import pytest
from pydantic import ValidationError


def _make_settings(**overrides):
    from app.core.config import Settings

    base = {
        "ENVIRONMENT": "production",
        "SECRET_KEY": "a" * 32,
        "DATABASE_URL": "postgresql://user:realpass@localhost/db",
        "ENCRYPTION_KEY_V1": "I1481cUgUuhB3wWew0a8edZ3SfGXNcpZDhcZPj_ir18=",
        "BLIND_INDEX_KEY_V1": "sUsCoDPYM7DguGCD4YwuwdxuUH8kryZx2hknOY70XcY=",
        "MYREHAB_SIGNING_KEY_V1": "real-signing-key-" + "x" * 32,
        "CRON_SECRET": "real-cron-secret-" + "x" * 16,
        "ANTHROPIC_API_KEY": "sk-ant-api03-realkey123",
        "DB_SSLMODE": "require",
        # conftest disables rate limiting suite-wide (RATE_LIMIT_ENABLED=false,
        # DISABLE_RATE_LIMIT=1). This helper builds a PRODUCTION Settings, where
        # the production safety guard requires rate limiting ON, so restore safe
        # values here -- otherwise the guard (correctly) rejects an unsafe prod
        # config and masks the secret-acceptance behaviour under test.
        "RATE_LIMIT_ENABLED": "true",
        "DISABLE_RATE_LIMIT": "0",
    }
    base.update(overrides)
    with pytest.MonkeyPatch.context() as mp:
        for k, v in base.items():
            mp.setenv(k, str(v))
        mp.delenv("ENVIRONMENT", raising=False)
        mp.setenv("ENVIRONMENT", base["ENVIRONMENT"])
        return Settings()


# ── ANTHROPIC_API_KEY ──────────────────────────────────────────────────────────


def test_anthropic_placeholder_rejected_in_production():
    with pytest.raises(ValidationError) as exc:
        _make_settings(ANTHROPIC_API_KEY="sk-ant-test-placeholder-not-used")
    assert "placeholder" in str(exc.value).lower()


def test_anthropic_real_key_accepted():
    s = _make_settings(ANTHROPIC_API_KEY="sk-ant-api03-realkey123")
    assert s.ANTHROPIC_API_KEY == "sk-ant-api03-realkey123"


# ── DATABASE_URL ───────────────────────────────────────────────────────────────


def test_database_url_placeholder_password_rejected():
    with pytest.raises(ValidationError) as exc:
        _make_settings(DATABASE_URL="postgresql://user:password@localhost/db")
    assert "placeholder" in str(exc.value).lower()


def test_database_url_real_password_accepted():
    s = _make_settings(DATABASE_URL="postgresql://user:Str0ngP@ss!@localhost/db")
    assert "Str0ngP" in s.DATABASE_URL


# ── OPENAI_API_KEY (optional) ──────────────────────────────────────────────────


def test_openai_placeholder_rejected_in_production():
    with pytest.raises(ValidationError) as exc:
        _make_settings(OPENAI_API_KEY="sk-proj-placeholder")
    assert "placeholder" in str(exc.value).lower()


def test_openai_empty_accepted():
    s = _make_settings(OPENAI_API_KEY="")
    assert s.OPENAI_API_KEY == ""


def test_blind_index_key_rejects_a_low_entropy_phrase():
    with pytest.raises(ValidationError) as exc:
        _make_settings(BLIND_INDEX_KEY_V1="x" * 44)
    assert "BLIND_INDEX_KEY_V1" in str(exc.value)
