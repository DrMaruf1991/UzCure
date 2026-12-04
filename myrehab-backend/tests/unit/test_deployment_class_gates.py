"""DEPLOYMENT_CLASS: staging behaves exactly as production at every former ENVIRONMENT gate.

Staging runs ENVIRONMENT=development (fixture_provider.py, measured on
myrehab-staging-api-1 2026-10-09), so every gate that read the label gave staging
development behaviour. Each case below is one former ENVIRONMENT-gated decision;
for each it proves: DEPLOYMENT_CLASS=staging (with staging's real
ENVIRONMENT=development) answers exactly what production answers, local/test
answer the development value, and unset keeps the previous label rule.
"""

from __future__ import annotations

import os

import pytest

from app.core import deployment_class as dc


def _settings_ok(**kw):
    from app.core.config import Settings

    try:
        Settings(_env_file=None, **kw)
        return True
    except Exception:
        return False


PG = "postgresql://u:s3cretLongPw@db:5432/x"  # pragma: allowlist secret -- deployment-settings test fixture


def _decisions(monkeypatch):
    from app.core import cors, encryption, malware_scan  # noqa: F401
    from app.core.config_contract import slot_name
    from app.core.otp_service import OTPService
    from app.core.rate_limit import _rate_limit_enabled
    from app.core.rate_middleware import _rate_limit_disabled
    from app.bootstrap import mobile_health
    from app.api.endpoints import auth
    from app.features.plan_generation.infrastructure import configured_policy, real_api_gate
    from app.features.plan_generation.infrastructure.embedding_provider import FixtureEmbeddingProvider
    import app.main as main

    def fixture_embeddings():
        try:
            FixtureEmbeddingProvider()
            return True
        except Exception:
            return False

    def otp_bypass():
        monkeypatch.setattr(auth.settings, "OTP_DEV_BYPASS_ENABLED", True, raising=False)
        from app.core import config

        monkeypatch.setattr(config.settings, "OTP_DEV_BYPASS_ENABLED", True, raising=False)
        return OTPService._dev_bypass_allowed()

    def otp_echo():
        monkeypatch.delenv("SMS_ENABLED", raising=False)
        monkeypatch.setattr(auth.settings, "OTP_ECHO_ENABLED", True, raising=False)
        return auth._should_echo_otp_in_response()

    def blind_index_fallback():
        monkeypatch.delenv("BLIND_INDEX_KEY_V1", raising=False)
        import app.core.config as config

        def boom():
            raise RuntimeError("no settings")

        monkeypatch.setattr(config, "get_settings", boom)
        try:
            encryption.blind_index_field("x", context="t")
            return True
        except Exception:
            return False

    def health_requires_shared_store():
        monkeypatch.setattr(mobile_health, "rate_limiter_condition", lambda: {"enforcement_scope": "memory", "store": {}})
        return mobile_health._shared_rate_limit_condition()["ready"] is False

    return {
        "llm_preflight_runs": main._real_deployment,
        "docs_hidden": lambda: not main._api_docs_enabled(),
        "real_api_gate_open": lambda: real_api_gate.closed_reason() is None,
        "unsigned_policy_permitted": configured_policy.unsigned_policy_permitted,
        "loopback_cors": lambda: cors.allows_loopback_origins(None),
        "rate_limit_enabled": _rate_limit_enabled,
        "rate_middleware_disabled": _rate_limit_disabled,
        "health_requires_shared_rate_store": health_requires_shared_store,
        "llm_fixture_mode_accepted": lambda: _settings_ok(ENVIRONMENT=os.environ["ENVIRONMENT"], DEPLOYMENT_CLASS=os.environ.get("DEPLOYMENT_CLASS", ""), DATABASE_URL=PG, LLM_FIXTURE_MODE=True),
        "sqlite_accepted": lambda: _settings_ok(ENVIRONMENT=os.environ["ENVIRONMENT"], DEPLOYMENT_CLASS=os.environ.get("DEPLOYMENT_CLASS", ""), DATABASE_URL="sqlite:///x.db"),
        "embedding_fixture_accepted": fixture_embeddings,
        "encryption_blind_index_fallback": blind_index_fallback,
        "ephemeral_encryption_key": encryption._ephemeral_key_allowed,
        "otp_memory_fallback": OTPService._allow_memory_fallback,
        "otp_dev_bypass": otp_bypass,
        "otp_echo": otp_echo,
        "slot": slot_name,
    }


PRODUCTION = {
    "llm_preflight_runs": True, "docs_hidden": True, "real_api_gate_open": True,
    "unsigned_policy_permitted": False, "loopback_cors": False, "rate_limit_enabled": True,
    "rate_middleware_disabled": False, "health_requires_shared_rate_store": True,
    "llm_fixture_mode_accepted": False, "sqlite_accepted": False, "embedding_fixture_accepted": False,
    "encryption_blind_index_fallback": False, "ephemeral_encryption_key": False,
    "otp_memory_fallback": False, "otp_dev_bypass": False, "otp_echo": False,
}


def _measure(monkeypatch, environment, declared):
    monkeypatch.setenv("ENVIRONMENT", environment)
    for name in ("REAL_API_GATE", "RATE_LIMIT_ENABLED", "DISABLE_RATE_LIMIT", "WEBSITE_SLOT_NAME"):
        monkeypatch.delenv(name, raising=False)
    if declared is None:
        monkeypatch.delenv("DEPLOYMENT_CLASS", raising=False)
    else:
        monkeypatch.setenv("DEPLOYMENT_CLASS", declared)
    out = {}
    for name, decide in _decisions(monkeypatch).items():
        with monkeypatch.context() as m:
            m.setenv("ENVIRONMENT", environment)
            out[name] = decide()
    return out


def test_staging_class_equals_production_at_every_former_environment_gate(monkeypatch):
    staging = _measure(monkeypatch, "development", "staging")
    assert staging.pop("slot") == "staging"
    assert staging == PRODUCTION


def test_production_class_and_label_agree(monkeypatch):
    declared = _measure(monkeypatch, "production", "production")
    assert declared.pop("slot") == "production"
    assert declared == PRODUCTION


def test_local_class_keeps_development_behaviour(monkeypatch):
    local = _measure(monkeypatch, "development", "local")
    local.pop("slot")
    assert local["unsigned_policy_permitted"] is True and local["loopback_cors"] is True
    assert local["real_api_gate_open"] is False and local["sqlite_accepted"] is True


def test_unset_is_a_real_deployment_whatever_the_label(monkeypatch):
    """S1 (2026-10-11): an undeclared class is REAL (fail closed). The previous label rule, under
    which staging's ENVIRONMENT=development answered as development, is gone: no gate reads the
    label (tests/architecture/test_no_environment_label_gates.py)."""
    unset = _measure(monkeypatch, "development", None)
    unset.pop("slot")
    assert unset["unsigned_policy_permitted"] is False and unset["loopback_cors"] is False
    assert unset["llm_preflight_runs"] is True and unset["sqlite_accepted"] is False
    assert unset["otp_dev_bypass"] is False and unset["otp_echo"] is False
    assert unset["rate_limit_enabled"] is True and unset["rate_middleware_disabled"] is False


def test_unknown_class_is_refused():
    with pytest.raises(dc.UnknownDeploymentClass):
        dc.real_deployment("Staging")
    assert not _settings_ok(ENVIRONMENT="production", DEPLOYMENT_CLASS="prod", DATABASE_URL=PG)
