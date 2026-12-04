"""Boot validates a true environment label and admission ships safe defaults (HX L-25/L-26).

HX L-25: ENVIRONMENT was free text. A mis-cased "Production" skipped the
production safety guard (is_production compares exactly) while the policy
loader lowercased it and treated the process as production; "local" admitted
an unsigned clinical policy. An unknown label now refuses to boot.
HX L-26: admission had no defaults, so a deploy that did not set all three
limits answered every Generate 503 GENERATION_CAPACITY_NOT_CONFIGURED. It
ships the measured staging limits (12 / 6) as defaults.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Settings

_DEPLOYED_SHAPE = {
    # A configuration a deployed (non-test) label validates against: PostgreSQL
    # URL with a non-placeholder password, a strong SSL mode, a non-placeholder
    # Anthropic value so only the label decides the outcome.
    "DATABASE_URL": "postgresql://app:Zx9-not-a-real-password@db.invalid:5432/myrehab",
    "DB_SSLMODE": "require",
    "ANTHROPIC_API_KEY": "sk-ant-api99-unit-test-value-not-a-key",
}


def _settings(monkeypatch, **env) -> Settings:
    for key, value in env.items():
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)
    return Settings(_env_file=None)


@pytest.mark.parametrize("label", ["Production", "local", "staging ", "prod", "dev"])
def test_an_unknown_environment_label_refuses_to_boot(monkeypatch, label):
    with pytest.raises(ValidationError, match="ENVIRONMENT"):
        _settings(monkeypatch, ENVIRONMENT=label, **_DEPLOYED_SHAPE)


@pytest.mark.parametrize("label", ["development", "test", "staging"])
def test_a_known_label_boots(monkeypatch, label):
    assert _settings(monkeypatch, ENVIRONMENT=label, **_DEPLOYED_SHAPE).ENVIRONMENT == label


def test_admission_ships_safe_defaults(monkeypatch):
    settings = _settings(
        monkeypatch,
        ENVIRONMENT="test",
        PLAN_GENERATION_ADMISSION_GLOBAL_LIMIT=None,
        PLAN_GENERATION_ADMISSION_CLINIC_LIMIT=None,
        PLAN_GENERATION_ADMISSION_RETRY_AFTER_SECONDS=None,
    )
    assert (
        settings.PLAN_GENERATION_ADMISSION_GLOBAL_LIMIT,
        settings.PLAN_GENERATION_ADMISSION_CLINIC_LIMIT,
        settings.PLAN_GENERATION_ADMISSION_RETRY_AFTER_SECONDS,
    ) == (12, 6, 30)
