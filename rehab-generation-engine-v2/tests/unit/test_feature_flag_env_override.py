"""Tests for the D-7 env-var override on feature flags.

The override is the emergency kill-switch documented in
"""

import os
from unittest.mock import patch

from app.services import feature_flags


def _clear_env():
    for k in list(os.environ):
        if k.startswith("FEATURE_FLAG_"):
            os.environ.pop(k, None)


def test_env_override_on_beats_disabled_db_flag():
    _clear_env()
    os.environ["FEATURE_FLAG_VALIDATOR_V2"] = "on"
    try:
        # DB path not touched because override returns early
        assert feature_flags.is_enabled("validator_v2") is True
    finally:
        _clear_env()


def test_env_override_off_beats_enabled_db_flag():
    _clear_env()
    os.environ["FEATURE_FLAG_VALIDATOR_V2"] = "off"

    class _FakeFlag:
        enabled = True
        allowed_clinics = None
        allowed_users = None
        rollout_percentage = 100.0

    try:
        with patch.dict(feature_flags._flag_cache, {"validator_v2": _FakeFlag()}, clear=False):
            assert feature_flags.is_enabled("validator_v2") is False
    finally:
        _clear_env()


def test_env_override_accepts_standard_truthy_values():
    _clear_env()
    for raw in ("1", "true", "True", "TRUE", "on", "yes", "YES"):
        os.environ["FEATURE_FLAG_VALIDATOR_V2"] = raw
        assert feature_flags.is_enabled("validator_v2") is True, (
            f"{raw!r} should be treated as TRUE"
        )
    _clear_env()


def test_env_override_accepts_standard_falsy_values():
    _clear_env()
    for raw in ("0", "false", "off", "no", "OFF"):
        os.environ["FEATURE_FLAG_VALIDATOR_V2"] = raw
        assert feature_flags.is_enabled("validator_v2") is False, (
            f"{raw!r} should be treated as FALSE"
        )
    _clear_env()


def test_env_override_ignores_garbage_values_falls_back_to_db():
    _clear_env()
    os.environ["FEATURE_FLAG_VALIDATOR_V2"] = "definitely-not-a-bool"
    try:
        # garbage → override returns None → fall through to DB; DB has no flag.
        assert feature_flags.is_enabled("validator_v2") is False
    finally:
        _clear_env()


def test_env_override_unset_means_db_is_authoritative():
    _clear_env()
    assert "FEATURE_FLAG_VALIDATOR_V2" not in os.environ
    # No flag in cache + no db session → False (default behavior preserved).
    assert feature_flags.is_enabled("validator_v2") is False
