"""The application boots without a key for a vendor the engine never routes (LM-23).

The provider wave removed every Anthropic/Gemini adapter: the engine routes
OpenAI only. app/core/config.py still refused to start without
ANTHROPIC_API_KEY, and with a placeholder one, and messages.py told the user to
set it. Host features that call Anthropic (llm_router) build that provider
only when the key is set and refuse at their own use.
"""

from __future__ import annotations

from app.core.config import Settings
from tests.unit.test_boot_refuses_an_unknown_environment_and_admits_by_default import (
    _DEPLOYED_SHAPE,
    _settings,
)


def test_the_app_boots_without_an_anthropic_key(monkeypatch):
    settings = _settings(monkeypatch, ENVIRONMENT="test", ANTHROPIC_API_KEY=None)
    assert settings.ANTHROPIC_API_KEY == ""


def test_an_anthropic_placeholder_does_not_stop_a_development_boot(monkeypatch):
    env = dict(_DEPLOYED_SHAPE, ANTHROPIC_API_KEY="placeholder")
    assert _settings(monkeypatch, ENVIRONMENT="development", **env).ANTHROPIC_API_KEY == "placeholder"


def test_the_not_configured_message_names_no_vendor_key():
    from app.core.messages import MessageKey, get_message

    for lang in ("en", "ru", "uz", "uz-Cyrl"):
        text = get_message(MessageKey.AI_NOT_CONFIGURED, lang)
        assert "ANTHROPIC" not in text and text
    assert get_message(MessageKey.AI_NOT_CONFIGURED, "uz-Cyrl") != get_message(MessageKey.AI_NOT_CONFIGURED, "uz")
