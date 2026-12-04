"""The plan chain's status reports the dispatch gate the serving chain really holds.

Open root (ledger, Astra connected review): protected health always reported
``plan_circuit_status_unavailable`` for plan generation. The production chain is
primary-only (no fallback, no circuit breaker), built as
RateLimitRetry(Recording(SpendTracking(OpenAI))). Its one live, process-wide
dispatch control is the provider-requested pause (``RateLimitGate``, LM-18):
after a 429 with Retry-After every plan dispatch in the process waits for it.
That state existed and was never reported: ``RateLimitRetryLLMProvider
.get_status_map`` forwarded to its inner layer and dropped its own gate, so a
real hold of every generation looked exactly like an idle process.

Invariants pinned here, against the real factory build path (empty
``llm_provider_configs`` -> environment bootstrap, as preview runs) and the real
OpenAI adapter (no request is sent; nothing is awaited on the wire):

* a live provider-requested pause is reported as a dispatch hold with its
  remaining seconds, for the provider name the chain was built for;
* a clear gate is NOT reported as a closed/healthy circuit: the gate observes
  only provider-requested pauses, never reachability, 5xx or quota, so provider
  health stays explicitly unverified;
* the report is scoped to this process (gates are per process).
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from app.features.plan_generation.infrastructure import llm_factory
from app.features.plan_generation.infrastructure.rate_limit_retry_provider import (
    RateLimitRetryLLMProvider,
)


class _EmptyProviderTable:
    """`llm_provider_configs` with no rows: the preview/bootstrap configuration."""

    def query(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def all(self):
        return []

    def close(self):
        pass


@pytest.fixture
def live_chain(monkeypatch):
    real_settings = llm_factory.get_settings()
    monkeypatch.setattr(
        llm_factory,
        "get_settings",
        lambda: SimpleNamespace(
            **{**{k: getattr(real_settings, k) for k in ("OPENAI_API_KEY", "ENVIRONMENT")},
               "LLM_FIXTURE_MODE": False}
        ),
    )
    monkeypatch.setattr(llm_factory, "_bootstrap_keys", lambda: {"openai": "sk-test-not-a-real-key"})
    monkeypatch.setattr(llm_factory, "SessionLocal", lambda: _EmptyProviderTable())
    monkeypatch.setattr(llm_factory, "_rate_gates", {})
    llm_factory.invalidate_cache()
    chain = llm_factory.build_llm_provider()
    yield chain
    llm_factory.invalidate_cache()


def _gate_of(chain):
    assert isinstance(chain, RateLimitRetryLLMProvider), type(chain).__name__
    return chain._gate


def test_the_built_chain_is_the_primary_only_gated_leaf(live_chain):
    # The shape the status contract is about: one gated, accounted primary leaf.
    gate = _gate_of(live_chain)
    assert llm_factory._rate_gates["openai"] is gate


def test_a_provider_requested_pause_is_reported_as_a_dispatch_hold(live_chain):
    _gate_of(live_chain).pause_until(time.monotonic() + 30.0)

    status = llm_factory.get_plan_chain_status()

    assert "error" not in status, status
    leaf = status["openai"]
    assert leaf["state"] == "rate_limited"
    assert leaf["is_open"] is True
    assert 0.0 < leaf["resume_in_s"] <= 30.0
    assert leaf["scope"] == "this_process"


def test_a_clear_gate_never_claims_a_closed_or_healthy_circuit(live_chain):
    status = llm_factory.get_plan_chain_status()

    leaf = status["openai"]
    assert leaf["state"] != "closed"
    assert leaf["is_open"] is False
    assert leaf["resume_in_s"] == 0.0
    # The gate cannot see a 5xx outage, an exhausted quota or an unreachable
    # provider; it must say so instead of implying health.
    assert leaf["provider_reachability"] == "unverified"


def test_the_hold_ends_when_the_provider_pause_ends(live_chain):
    gate = _gate_of(live_chain)
    gate.pause_until(time.monotonic() - 1.0)  # a pause already over

    leaf = llm_factory.get_plan_chain_status()["openai"]

    assert (leaf["state"], leaf["is_open"], leaf["resume_in_s"]) == ("dispatch_not_held", False, 0.0)


def test_an_unbuilt_chain_still_reports_absence(monkeypatch):
    monkeypatch.setattr(llm_factory, "_cache", {})
    assert llm_factory.get_plan_chain_status() == {"error": "plan_chain_not_built"}


def test_an_uninstrumented_chain_still_reports_unavailable(monkeypatch):
    monkeypatch.setattr(llm_factory, "_cache", {"chain": (0, object())})
    assert llm_factory.get_plan_chain_status() == {"error": "plan_circuit_status_unavailable"}
