def test_textup_config_defaults():
    from app.core.config import settings

    assert settings.SMS_PROVIDER == "textup"
    assert settings.TEXTUP_AUTH_BASE_URL == "https://api-auth.textup.uz"
    assert settings.TEXTUP_SMS_BASE_URL == "https://sms-api.textup.uz"
    assert settings.TEXTUP_USER_ID == ""
    assert settings.TEXTUP_NICKNAME_ID == ""
    assert settings.TEXTUP_TEMPLATE_ID == ""
    # Secrets exist but default empty (optional at startup, like Eskiz).
    assert settings.TEXTUP_EMAIL == ""
    assert settings.TEXTUP_PASSWORD == ""
