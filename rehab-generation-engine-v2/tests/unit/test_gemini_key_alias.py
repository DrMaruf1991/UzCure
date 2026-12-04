"""GOOGLE_GEMINI_API_KEY must also accept GOOGLE_API_KEY.

WHAT WAS WRONG. Production set the Gemini credential as `GOOGLE_API_KEY`, but the
settings field only read `GOOGLE_GEMINI_API_KEY`. The names never matched, so
`settings.GOOGLE_GEMINI_API_KEY` was silently empty and the environment bootstrap
path for Gemini could not work at all.

WHY NOBODY NOTICED. `GeminiLLMProvider` takes `api_key=key` from the
`llm_provider_configs` row and — unlike the Anthropic and OpenAI builders, which
use `key or None` and fall back to settings — has no env fallback. So nothing
ever read this value, and an empty setting looked exactly like a working one.

`GOOGLE_API_KEY` is the name Google's own console hands you, so it is the more
likely thing an operator sets. Both names are accepted rather than requiring the
longer one.
"""

import pytest
from cryptography.fernet import Fernet

from app.core.config import Settings

REQUIRED = {
    "SECRET_KEY": "x" * 32,
    "ENCRYPTION_KEY_V1": Fernet.generate_key().decode(),
    "MYREHAB_SIGNING_KEY_V1": "y" * 32,
    "CRON_SECRET": "z" * 16,
    "DATABASE_URL": "postgresql://u:p@h:5432/d?sslmode=require",
    "ANTHROPIC_API_KEY": "sk-ant-test",
    "DB_SSLMODE": "require",
}


def build(monkeypatch, **overrides):
    for k in ("GOOGLE_GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    for k, v in {**REQUIRED, **overrides}.items():
        monkeypatch.setenv(k, v)
    return Settings()


def test_reads_the_canonical_name(monkeypatch):
    s = build(monkeypatch, GOOGLE_GEMINI_API_KEY="canonical-key")
    assert s.GOOGLE_GEMINI_API_KEY == "canonical-key"


def test_reads_google_api_key_alias(monkeypatch):
    """THE regression: this is how production actually had it set, and it
    resolved to empty."""
    s = build(monkeypatch, GOOGLE_API_KEY="alias-key")
    assert s.GOOGLE_GEMINI_API_KEY == "alias-key"


def test_canonical_name_wins_when_both_are_set(monkeypatch):
    """Deterministic precedence, so a leftover alias cannot shadow an explicitly
    set canonical value."""
    s = build(monkeypatch, GOOGLE_GEMINI_API_KEY="canonical", GOOGLE_API_KEY="alias")
    assert s.GOOGLE_GEMINI_API_KEY == "canonical"


def test_defaults_to_empty_when_neither_is_set(monkeypatch):
    """Absent must stay absent — Gemini is optional and an empty key disables the
    leg rather than failing a boot."""
    s = build(monkeypatch)
    assert s.GOOGLE_GEMINI_API_KEY == ""


@pytest.mark.parametrize("name", ["GOOGLE_GEMINI_API_KEY", "GOOGLE_API_KEY"])
def test_either_name_is_enough_to_enable_the_leg(monkeypatch, name):
    s = build(monkeypatch, **{name: "some-key"})
    assert s.GOOGLE_GEMINI_API_KEY, f"{name} must populate the Gemini credential"
