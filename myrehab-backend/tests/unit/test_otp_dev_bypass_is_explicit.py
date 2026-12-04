"""The universal OTP '000000' is an explicit opt-in, never a side effect of a host's name.

`verify_otp` accepted '000000' whenever ENVIRONMENT != production. Staging runs
ENVIRONMENT=development, so the bypass was live on the public staging host: a
phone number was a credential. The gate is now two conditions, both required:
a development/test ENVIRONMENT *and* OTP_DEV_BYPASS_ENABLED=true (default
False), following OTP_ECHO_ENABLED. These tests exercise the real service with
no OTP stored, so a refusal reads as the ordinary "not found", never a crash.
"""

from __future__ import annotations

import pytest

from app.core import config
from app.core.otp_service import OTPService

PHONE = "+998901234599"


@pytest.fixture
def bypass_flag(monkeypatch):
    def _set(value: bool) -> None:
        monkeypatch.setattr(config.settings, "OTP_DEV_BYPASS_ENABLED", value, raising=False)

    return _set


def test_development_without_the_flag_refuses_the_universal_code(monkeypatch, bypass_flag):
    """Exactly staging's configuration: ENVIRONMENT=development, flag unset (any class)."""
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("DEPLOYMENT_CLASS", "local")
    bypass_flag(False)
    ok, message = OTPService().verify_otp(PHONE, "000000")
    assert ok is False
    assert "bypass" not in message.lower()


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_the_flag_cannot_enable_the_bypass_outside_development(
    monkeypatch, bypass_flag, environment
):
    # S1: a real class refuses the bypass whatever the label (staging runs "development").
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("DEPLOYMENT_CLASS", environment)
    bypass_flag(True)
    ok, message = OTPService().verify_otp(PHONE, "000000")
    assert ok is False
    assert "bypass" not in message.lower()


@pytest.mark.parametrize("environment", ["local", "test"])
def test_the_bypass_is_accepted_only_with_the_flag_in_a_development_environment(
    monkeypatch, bypass_flag, environment
):
    monkeypatch.setenv("DEPLOYMENT_CLASS", environment)
    monkeypatch.setenv("ENVIRONMENT", "production")  # the label decides nothing
    bypass_flag(True)
    ok, message = OTPService().verify_otp(PHONE, "000000")
    assert ok is True
    assert message == "OK (dev bypass)"


def test_the_setting_defaults_off():
    """The default is the safe one; the production guard test covers the refusal."""
    assert config.Settings.model_fields["OTP_DEV_BYPASS_ENABLED"].default is False
