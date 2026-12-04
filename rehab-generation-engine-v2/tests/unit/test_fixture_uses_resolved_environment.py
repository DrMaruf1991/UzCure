"""Fixture authority must use the same resolved deployment class as runtime settings.

UPDATED (S1/ENV-1, 2026-10-11): the resolved value is DEPLOYMENT_CLASS, not the
ENVIRONMENT label (staging ran ENVIRONMENT=development with no class and every
label-keyed guard treated it as a laptop). Each case passes the label AND its
class through the constructor; the environment underneath holds the opposite.
"""
import os
from unittest.mock import patch
import pytest
from pydantic import ValidationError
from tests.unit.test_config_production_guard import _CLASS_FOR_LABEL, _base_env

@pytest.mark.parametrize("target", ["staging", "production"])
def test_explicit_deployed_environment_cannot_inherit_test_fixture_permission(target):
    from app.core.config import Settings
    with patch.dict(os.environ, _base_env("test"), clear=True):
        with pytest.raises(ValidationError, match="LLM_FIXTURE_MODE"):
            Settings(_env_file=None, ENVIRONMENT=target, DEPLOYMENT_CLASS=_CLASS_FOR_LABEL[target], LLM_FIXTURE_MODE=True)

@pytest.mark.parametrize("target", ["development", "test", "testing"])
def test_explicit_local_environment_has_local_fixture_permission(target):
    from app.core.config import Settings
    with patch.dict(os.environ, _base_env("production"), clear=True):
        settings = Settings(_env_file=None, ENVIRONMENT=target, DEPLOYMENT_CLASS=_CLASS_FOR_LABEL[target], LLM_FIXTURE_MODE=True)
        assert settings.ENVIRONMENT == target
        assert settings.LLM_FIXTURE_MODE is True

@pytest.mark.parametrize("target", ["staging", "production"])
def test_real_provider_mode_remains_available(target):
    from app.core.config import Settings
    with patch.dict(os.environ, _base_env("test"), clear=True):
        settings = Settings(_env_file=None, ENVIRONMENT=target, DEPLOYMENT_CLASS=_CLASS_FOR_LABEL[target], LLM_FIXTURE_MODE=False)
        assert settings.LLM_FIXTURE_MODE is False

@pytest.mark.parametrize("field,value,match", [
    ("DATABASE_URL", "sqlite:///:memory:", "SQLite"),
    ("DB_SSLMODE", "disable", "DB_SSLMODE"),
    ("OPENAI_API_KEY", "sk-placeholder", "OPENAI_API_KEY"),
])
def test_production_guards_share_resolved_environment(field, value, match):
    from app.core.config import Settings
    with patch.dict(os.environ, _base_env("test"), clear=True):
        with pytest.raises(ValidationError, match=match):
            Settings(_env_file=None, ENVIRONMENT="production", DEPLOYMENT_CLASS="production", **{field: value})

@pytest.mark.parametrize("field,value", [
    ("DATABASE_URL", "sqlite:///:memory:"),
    ("DB_SSLMODE", "disable"),
    ("OPENAI_API_KEY", "sk-placeholder"),
])
def test_test_guards_share_resolved_environment(field, value):
    from app.core.config import Settings
    with patch.dict(os.environ, _base_env("production"), clear=True):
        settings = Settings(_env_file=None, ENVIRONMENT="test", DEPLOYMENT_CLASS="test", **{field: value})
        assert getattr(settings, field) == value
