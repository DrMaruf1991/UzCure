"""The release-gate harness never hands a server a provider key or runs a mistyped fault."""

import pytest

from app.core.config import Settings
from tests.gates import _fault_server, _stack


def test_gate_servers_carry_no_provider_credential(monkeypatch):
    monkeypatch.setenv("TEST_DATABASE_URL", "postgresql://postgres@127.0.0.1:1/myrehab_test")
    for name in _stack.PROVIDER_KEYS:
        monkeypatch.setenv(name, "must-not-reach-a-gate-server")

    assert not _stack.PROVIDER_KEYS & set(_stack.server_env())
    assert not _stack.PROVIDER_KEYS & set(_stack.server_env(OPENAI_API_KEY="passed-by-hand"))
    assert _stack.server_env(PLAN_V3_POLICY_BUNDLE="{}")["PLAN_V3_POLICY_BUNDLE"] == "{}"


def test_every_provider_key_config_reads_is_dropped():
    # A key added to config.py later must be added to PROVIDER_KEYS too.
    names = set()
    for name, field in Settings.model_fields.items():
        if name.endswith("_API_KEY"):
            names |= {name, *getattr(field.validation_alias, "choices", ())}
    assert names and names <= _stack.PROVIDER_KEYS


def test_a_fault_names_a_known_kind_and_one_stage_once():
    assert _fault_server.parse_faults(["timeout:a:2", "slow:b"]) == {
        "a": ("timeout", 2),
        "b": ("slow", 1),
    }
    with pytest.raises(ValueError, match="unknown fault kind"):
        _fault_server.parse_faults(["server-error:a"])
    with pytest.raises(ValueError, match="second --fault"):
        _fault_server.parse_faults(["timeout:a", "slow:a"])


def test_the_fault_server_refuses_to_start_outside_fixture_mode(monkeypatch):
    monkeypatch.delenv("LLM_FIXTURE_MODE", raising=False)
    with pytest.raises(SystemExit):
        _fault_server.main(["--port", "1"])
