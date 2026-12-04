import pytest

from app.services import sms_service as sms_mod
from app.services.sms_service import SMSService, TextUpSMSProvider, EskizSMSProvider


@pytest.mark.asyncio
async def test_default_provider_is_textup(monkeypatch):
    monkeypatch.setattr(sms_mod.settings, "SMS_ENABLED", True)
    monkeypatch.setattr(sms_mod.settings, "SMS_PROVIDER", "textup")
    service = SMSService()
    assert isinstance(service.provider, TextUpSMSProvider)


@pytest.mark.asyncio
async def test_eskiz_provider_selectable(monkeypatch):
    monkeypatch.setattr(sms_mod.settings, "SMS_ENABLED", True)
    monkeypatch.setattr(sms_mod.settings, "SMS_PROVIDER", "eskiz")
    service = SMSService()
    assert isinstance(service.provider, EskizSMSProvider)


@pytest.mark.asyncio
async def test_unknown_provider_falls_back_to_textup(monkeypatch):
    monkeypatch.setattr(sms_mod.settings, "SMS_ENABLED", True)
    monkeypatch.setattr(sms_mod.settings, "SMS_PROVIDER", "nonsense")
    service = SMSService()
    assert isinstance(service.provider, TextUpSMSProvider)


@pytest.mark.asyncio
async def test_sms_service_disabled_mode_skips_network(monkeypatch):
    monkeypatch.setattr(sms_mod.settings, "SMS_ENABLED", False)
    service = SMSService()
    result = await service.send_sms("+998901234567", "hello")
    assert result["success"] is True
    assert result["provider"] == "disabled"


@pytest.mark.asyncio
async def test_sms_service_enabled_uses_textup(monkeypatch):
    monkeypatch.setattr(sms_mod.settings, "SMS_ENABLED", True)
    monkeypatch.setattr(sms_mod.settings, "SMS_PROVIDER", "textup")
    service = SMSService()

    seen: dict = {}

    # Signature tracks the provider interface: send_sms forwards the template
    # name so a moderated provider can attach the matching approved templateId.
    async def _fake_send(phone: str, message: str, template_name: str | None = None) -> bool:
        seen["template_name"] = template_name
        return True

    service.provider.send = _fake_send  # type: ignore[assignment]
    result = await service.send_sms("+998901234567", "otp", "register_otp")
    assert result["success"] is True
    assert result["provider"] == "TextUpSMSProvider"
    # Pin the forwarding, not just the success: dropping it silently is exactly
    # how account_setup_link lost its templateId and dead-lettered.
    assert seen["template_name"] == "register_otp"


def test_otp_templates_match_approved_textup_template_and_fit_limit():
    # OTP text must match the approved UzCure TextUp template, whose verified
    # pattern is (`%w+` is TextUp's variable mask for the code):
    #     UzCure saytiga kirish uchun tasdiqlash kodingiz %w+ Kodni hech kimga bermang.
    # Rewording either string without re-approving the template makes TextUp
    # reject sends with "message does not match template pattern".
    expected = "UzCure saytiga kirish uchun tasdiqlash kodingiz 123456. Kodni hech kimga bermang."
    register_msg = SMSService._register_otp_message("123456")
    reset_msg = SMSService._reset_password_otp_message("123456")

    assert register_msg == expected
    assert reset_msg == expected

    # The literal (non-variable) segments are what TextUp validates.
    for msg in (register_msg, reset_msg):
        assert msg.startswith("UzCure saytiga kirish uchun tasdiqlash kodingiz ")
        assert msg.endswith(" Kodni hech kimga bermang.")

    assert len(register_msg) <= 150
    assert len(reset_msg) <= 150
