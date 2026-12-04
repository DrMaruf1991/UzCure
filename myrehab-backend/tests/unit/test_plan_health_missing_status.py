"""A working shared router cannot certify an unobserved clinical provider."""
import pytest

from app.api.endpoints.health import _aggregate_provider_status
from app.features.plan_generation.infrastructure import llm_factory


@pytest.mark.parametrize("plan", [{}, {"error": "status_unavailable"}])
def test_missing_plan_status_cannot_report_all_healthy(plan):
    assert _aggregate_provider_status({
        "router": {"openai": {"state": "closed"}},
        "plan_generation": plan,
    }) == "degraded"


def test_unbuilt_chain_reports_absent_observation(monkeypatch):
    monkeypatch.setattr(llm_factory, "_cache", {})
    assert llm_factory.get_plan_chain_status() == {"error": "plan_chain_not_built"}


def test_single_provider_without_circuit_does_not_invent_health(monkeypatch):
    monkeypatch.setattr(llm_factory, "_cache", {"chain": (0, object())})
    assert llm_factory.get_plan_chain_status() == {"error": "plan_circuit_status_unavailable"}


def test_instrumented_chain_preserves_its_actual_state(monkeypatch):
    class Chain:
        def get_status_map(self):
            return {"openai": {"state": "open", "failures": 3}}
    monkeypatch.setattr(llm_factory, "_cache", {"chain": (0, Chain())})
    assert llm_factory.get_plan_chain_status() == {"openai": {"state": "open", "failures": 3}}
