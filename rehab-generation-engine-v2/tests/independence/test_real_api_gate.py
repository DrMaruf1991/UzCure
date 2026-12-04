"""REAL_API_GATE and the offline network guard (owner's zero-waste rule)."""
import socket

import pytest

from app.features.plan_generation.infrastructure import real_api_gate
from app.features.plan_generation.infrastructure.real_api_gate import RealApiGateClosed

DECLARED = {
    "REAL_API_GATE": "on", "REAL_API_PURPOSE": "milestone validation", "REAL_API_RUN_ID": "run-1",
    "REAL_API_EXPECTED": "3 calls, complete plan", "REAL_API_WHY_NOT_OFFLINE": "real model output",
}


def test_inside_a_test_the_gate_defers_to_the_network_guard():
    real_api_gate.check("openai", "assess")  # a test's client is its own double; sockets are guarded


@pytest.mark.parametrize("env,extra,allowed", [
    ("development", {}, False),
    ("development", {"REAL_API_GATE": "on"}, False),
    ("development", DECLARED, True),
    ("staging", {}, True),
    ("production", {}, True),
    ("", {}, False),
])
def test_gate_outside_tests(monkeypatch, tmp_path, env, extra, allowed):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    for name in list(DECLARED):
        monkeypatch.delenv(name, raising=False)
    # A declared gate reserves every paid request against the shared engineering
    # spend guard (06d1d08); here it is configured, so the gate's own rule decides.
    from app.features.plan_generation.infrastructure import engineering_spend_budget as budget

    ledger = str(tmp_path / "engineering.sqlite")
    budget.initialize(ledger, "gate-test", opening_cost_usd="0", proof_reference="synthetic: no prior spend")
    monkeypatch.setenv("ENGINEERING_SPEND_LEDGER", ledger)
    monkeypatch.setenv("ENGINEERING_SPEND_SCOPE", "gate-test")
    monkeypatch.setenv("ENVIRONMENT", env)
    # S1/ENV-1: the gate follows the declared DEPLOYMENT_CLASS; the label is inert.
    monkeypatch.setenv("DEPLOYMENT_CLASS", env if env in ("staging", "production") else "local")
    for name, value in extra.items():
        monkeypatch.setenv(name, value)
    if allowed:
        real_api_gate.check("openai", "assess")
    else:
        with pytest.raises(RealApiGateClosed):
            real_api_gate.check("openai", "assess")


@pytest.mark.expects_refused_connection
def test_a_real_provider_sdk_cannot_reach_the_network_inside_a_test():
    import openai

    client = openai.OpenAI(api_key="sk-test-not-a-key", max_retries=0, timeout=5)
    with pytest.raises(openai.APIConnectionError):
        client.responses.create(model="gpt-test", input="x")


@pytest.mark.expects_refused_connection
def test_an_external_connection_fails_the_test_immediately():
    with pytest.raises(Exception, match="offline test"):
        socket.create_connection(("api.openai.com", 443), timeout=1)


@pytest.mark.expects_refused_connection
def test_a_name_lookup_is_refused_before_it_leaves_the_machine():
    # A DNS query is itself outbound traffic, and a guard that waits for connect() records nothing when the
    # lookup fails (offline machine, slow resolver): the refusal must happen at resolution. ".invalid" never
    # resolves (RFC 2606), so an unguarded lookup always ends in gaierror instead of the guard's refusal.
    from tests import conftest

    with pytest.raises(Exception, match="offline test"):
        socket.getaddrinfo("provider.invalid", 443)
    assert "provider.invalid" in conftest._REFUSED


@pytest.mark.expects_refused_connection
def test_a_swallowed_refusal_is_still_recorded_for_teardown():
    from tests import conftest

    try:
        socket.create_connection(("eutils.ncbi.nlm.nih.gov", 443), timeout=1)
    except Exception:
        pass  # a client that retries or swallows the error must not hide the attempt
    assert conftest._REFUSED, "the refused attempt (resolved address) must be recorded"


def test_a_declared_gate_without_its_spend_guard_is_refused_before_any_request(monkeypatch):
    from app.features.plan_generation.infrastructure.engineering_spend_budget import EngineeringSpendRefused

    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("ENGINEERING_SPEND_LEDGER", raising=False)
    monkeypatch.delenv("ENGINEERING_SPEND_SCOPE", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "development")
    for name, value in DECLARED.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(EngineeringSpendRefused):
        real_api_gate.check("openai", "assess")
