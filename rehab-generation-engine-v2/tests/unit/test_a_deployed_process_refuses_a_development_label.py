"""A deployed process refuses to boot under a development/test label (ROOT 1).

REPRODUCED ON THE DEPLOYED SYSTEM, 2026-10-10: staging app.env carries
ENVIRONMENT=development (read-only grep on the host). Every gate keyed on the
label (unsigned clinical policy, fixture modes, rate limiting, OTP echo,
signing-key requirement) treated the staging service as a laptop.

Invariant: when the process is a deployed service -- DEPLOYED=true, which only
the deployment sets, or a declared real DEPLOYMENT_CLASS -- ENVIRONMENT must be
staging or production, else Settings refuses to construct.

UPDATED (S1/ENV-1, 2026-10-11): "local runs and the test suite set neither
signal" is gone. That clause let a process with NO class start under any label,
which is exactly staging today (staging-probes/S1-engine/before.txt:
DEPLOYMENT_CLASS=<unset>, ENVIRONMENT=development), and every gate then read
the label. Every process now declares its class; an undeclared one refuses.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Settings

_SHAPE = {
    "DATABASE_URL": "postgresql://app:Zx9-not-a-real-password@db.invalid:5432/myrehab",
    "DB_SSLMODE": "require",
    "ARTIFACT_SIGNING_KEY": "k" * 64,
    "DEPLOYMENT_CLASS": "local",
    "DEPLOYED": None,
    # The production safety guard is a separate check; keep it out of the way.
    "DISABLE_RATE_LIMIT": None,
    "RATE_LIMIT_ENABLED": None,
}


def _settings(monkeypatch, **env) -> Settings:
    merged = {**_SHAPE, **env}
    for key, value in merged.items():
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)
    return Settings(_env_file=None)


@pytest.mark.parametrize("label", ["development", "test", "testing"])
def test_deployed_flag_with_a_development_label_refuses_to_boot(monkeypatch, label):
    with pytest.raises(ValidationError, match="deployed service"):
        _settings(monkeypatch, ENVIRONMENT=label, DEPLOYED="true")


@pytest.mark.parametrize("label", ["staging"])
def test_deployed_flag_with_a_deployed_label_boots(monkeypatch, label):
    settings = _settings(monkeypatch, ENVIRONMENT=label, DEPLOYED="true", DEPLOYMENT_CLASS=label)
    assert settings.DEPLOYED is True and settings.ENVIRONMENT == label


def test_deployed_production_label_passes_this_guard(monkeypatch):
    # Production may still refuse for its own unsafe-config list; never for the label.
    try:
        _settings(monkeypatch, ENVIRONMENT="production", DEPLOYED="true", DEPLOYMENT_CLASS="production")
    except ValidationError as exc:
        assert "deployed service" not in str(exc)


def test_declared_real_deployment_class_with_development_label_refuses(monkeypatch):
    with pytest.raises(ValidationError, match="DEPLOYMENT_CLASS"):
        _settings(monkeypatch, ENVIRONMENT="development", DEPLOYMENT_CLASS="staging")


@pytest.mark.parametrize(("label", "declared"), [("development", "local"), ("test", "test")])
def test_declared_local_and_test_runs_are_unaffected(monkeypatch, label, declared):
    assert _settings(monkeypatch, ENVIRONMENT=label, DEPLOYMENT_CLASS=declared).DEPLOYED is False


@pytest.mark.parametrize("label", ["development", "test", "staging", "production"])
def test_an_undeclared_process_refuses_to_boot_under_any_label(monkeypatch, label):
    with pytest.raises(ValidationError, match="DEPLOYMENT_CLASS is not set"):
        _settings(monkeypatch, ENVIRONMENT=label, DEPLOYMENT_CLASS=None)
