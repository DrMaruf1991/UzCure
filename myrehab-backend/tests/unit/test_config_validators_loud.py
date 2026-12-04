"""
Config validator loud-fail tests (P1 audit #7 + P2 audit #13).
Asserts startup fails with ValueError on out-of-range values,
not silent clamp.
"""

import pytest
from pydantic import ValidationError


def _make_settings(**overrides):
    from app.core.config import Settings

    base = {
        "SECRET_KEY": "a" * 32,
        "DATABASE_URL": "postgresql://x:x@localhost/x",
        "ENCRYPTION_KEY_V1": "I1481cUgUuhB3wWew0a8edZ3SfGXNcpZDhcZPj_ir18=",
        "BLIND_INDEX_KEY_V1": "sUsCoDPYM7DguGCD4YwuwdxuUH8kryZx2hknOY70XcY=",
        "MYREHAB_SIGNING_KEY_V1": "signing-key-" + "x" * 32,
        "CRON_SECRET": "cron-secret-" + "x" * 16,
        "ANTHROPIC_API_KEY": "sk-ant-test-placeholder",
    }
    base.update(overrides)
    with pytest.MonkeyPatch.context() as mp:
        for k, v in base.items():
            mp.setenv(k, str(v))
        return Settings()


def test_cumulative_timeout_above_ceiling_raises():
    with pytest.raises(ValidationError) as exc_info:
        _make_settings(CLAUDE_TOOL_CUMULATIVE_TIMEOUT=600)
    assert "540" in str(exc_info.value)


def test_cumulative_timeout_at_ceiling_ok():
    s = _make_settings(CLAUDE_TOOL_CUMULATIVE_TIMEOUT=540)
    assert s.CLAUDE_TOOL_CUMULATIVE_TIMEOUT == 540


def test_round_timeout_above_ceiling_raises():
    with pytest.raises(ValidationError) as exc_info:
        _make_settings(CLAUDE_TOOL_ROUND_TIMEOUT=400)
    assert "300" in str(exc_info.value)


def test_round_timeout_at_ceiling_ok():
    s = _make_settings(CLAUDE_TOOL_ROUND_TIMEOUT=300)
    assert s.CLAUDE_TOOL_ROUND_TIMEOUT == 300
