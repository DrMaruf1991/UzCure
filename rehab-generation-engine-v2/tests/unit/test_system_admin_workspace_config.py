"""The assembled host consumes the engine-owned Settings class."""
import pytest

from app.core.config import Settings


def test_admin_workspace_opt_in_is_declared_and_disabled_by_default(monkeypatch):
    monkeypatch.delenv("WORKSPACE_SYSTEM_ADMIN_ACCESS_ENABLED", raising=False)
    settings = Settings(_env_file=None, WORKSPACE_ACCESS_ENABLED=False)
    assert settings.WORKSPACE_SYSTEM_ADMIN_ACCESS_ENABLED is False


@pytest.mark.parametrize("configured,expected", [("true", True), ("false", False)])
def test_admin_workspace_opt_in_is_read_from_deployment_config(monkeypatch, configured, expected):
    monkeypatch.setenv("WORKSPACE_SYSTEM_ADMIN_ACCESS_ENABLED", configured)
    settings = Settings(_env_file=None, WORKSPACE_ACCESS_ENABLED=False)
    assert settings.WORKSPACE_SYSTEM_ADMIN_ACCESS_ENABLED is expected
