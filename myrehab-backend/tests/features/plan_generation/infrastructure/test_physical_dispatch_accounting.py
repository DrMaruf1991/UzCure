"""Count actual leaf dispatches through real retry/fallback wrappers, without HTTP."""
import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.application.ports import LLMRequest, LLMResponse
from app.features.plan_generation.domain.errors import ContextOverflowError
from app.features.plan_generation.infrastructure import llm_factory
from app.features.plan_generation.infrastructure import rate_limit_retry_provider as retry
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider


class ProviderError(Exception):
    def __init__(self, status, message, usage=None):
        super().__init__(message)
        self.status_code = status
        self.usage = usage


def response():
    return LLMResponse(tool_input={"ok": True}, raw_text="", input_tokens=100, output_tokens=20,
                       cache_read_tokens=0, cache_creation_tokens=0, latency_ms=10, estimated_cost_usd=0.02,
                       model="stub-model")


class Leaf:
    def __init__(self, outcomes, events, name):
        self.outcomes = iter(outcomes)
        self.events = events
        self.name = name
        self._model = "stub-model"

    async def call_with_tool(self, request):
        self.events.append(("dispatch", self.name))
        result = next(self.outcomes)
        if isinstance(result, BaseException):
            raise result
        return result


class Session:
    def __init__(self, names):
        self.rows = [SimpleNamespace(name=name, api_key_encrypted="stub-key", default_model="stub-model", is_enabled=True) for name in names]

    def query(self, *args): return self
    def filter(self, *args): return self
    def order_by(self, *args): return self
    def all(self): return self.rows
    def close(self): pass


@pytest.fixture
def harness(monkeypatch):
    rows, events = [], []
    old_calls = spend_ledger._CALLS.set([])
    old_context = call_ledger._CONTEXT.set({"job_id": "physical-contract", "attempt_no": 1, "next_index": 0})
    monkeypatch.setattr(llm_factory, "_cache", {})
    monkeypatch.setattr(llm_factory, "_row_preflight", {})
    monkeypatch.setattr(llm_factory, "_breaker_for", lambda name: None)
    monkeypatch.setattr(retry, "_MAX_ATTEMPTS", 1)
    monkeypatch.setattr(retry, "_BACKOFF_SECONDS", (0.0,))
    # This file counts DISPATCHES through the real retry/fallback wrappers; it
    # is not about which vendor is tier-aware. Without this, C2's tier-aware
    # admission gate (P1-T6) would drop every "anthropic" fixture row and
    # collapse these two-leg chains to one leaf.
    monkeypatch.setattr(llm_factory, "_TIER_AWARE_PROVIDERS", frozenset({"openai", "anthropic"}))

    async def pending(self, ctx, index, stage, sha, request, **kwargs):
        events.append(("pending", index))
        rows.append({"index": index, "stage": stage, "prompt_sha": sha})
        return index

    async def finalise(self, row_id, outcome, usage, error_class, elapsed_ms, resp, observation=None, **kwargs):
        rows[row_id].update(outcome=outcome, usage=usage, response_json=getattr(resp, "tool_input", None))

    monkeypatch.setattr(RecordingLLMProvider, "_insert_pending", pending)
    monkeypatch.setattr(RecordingLLMProvider, "_finalise", finalise)

    def build(**scripts):
        leaves = {name: Leaf(script, events, name) for name, script in scripts.items()}
        monkeypatch.setattr(llm_factory, "SessionLocal", lambda: Session(leaves))
        monkeypatch.setattr(llm_factory, "_PROVIDER_BUILDERS", {name: (lambda key, model, leaf=leaf: leaf) for name, leaf in leaves.items()})
        return llm_factory.build_llm_provider()

    yield build, rows, events
    spend_ledger._CALLS.reset(old_calls)
    call_ledger._CONTEXT.reset(old_context)


def request():
    return LLMRequest(system=[], user_message="contract only", tool_schema={}, tool_name="test", generation_stage="verify_complete_artifact")


def test_a_429_retries_on_its_own_leg_without_touching_the_backup(harness):
    """A 429 retries on ITS OWN leg (C2): openai's 429 is retried on openai,
    never handed to anthropic — a 429 never fails over."""
    build, rows, events = harness
    provider = build(openai=[ProviderError(429, "rate limit"), response()], anthropic=[ProviderError(503, "unavailable")])
    asyncio.run(provider.call_with_tool(request()))
    assert len(rows) == 2
    assert [row["outcome"] for row in rows] == ["provider_error", "completed"]
    assert [event[0] for event in events] == ["pending", "dispatch"] * 2
    assert len({row["prompt_sha"] for row in rows}) == 1
    assert rows[-1]["response_json"] == {"ok": True}
    totals = spend_ledger.totals()
    assert totals["physical_calls"] == 2
    assert totals["aborted_calls"] == 1
    assert totals["unknown_usage_calls"] == 1
    assert totals["cost_is_partial"] is True
    assert totals["estimated_cost_usd"] == pytest.approx(0.02)
    assert totals["call_entries"][0]["estimated_cost_usd"] is None
    assert totals["call_entries"][0]["input_tokens"] is None


def test_a_failed_primary_fails_over_and_the_backup_retries_its_own_429(harness):
    """The genuine fallback path, still exercised under C2: openai is DOWN (a
    plain 503, not rate-limit-shaped) and fails over to anthropic; anthropic's
    own leg then hits a 429 and retries once (`_accounted_leaf` wraps every
    admitted leg, including a failover leg, not only the primary) before
    succeeding. Three physical dispatches, not the two-leg minimum."""
    build, rows, events = harness
    provider = build(
        openai=[ProviderError(503, "unavailable")],
        anthropic=[ProviderError(429, "rate limit"), response()],
    )
    asyncio.run(provider.call_with_tool(request()))
    assert len(rows) == 3
    assert [row["outcome"] for row in rows] == ["provider_error", "provider_error", "completed"]
    assert [event[0] for event in events] == ["pending", "dispatch"] * 3
    assert len({row["prompt_sha"] for row in rows}) == 1
    assert rows[-1]["response_json"] == {"ok": True}
    totals = spend_ledger.totals()
    assert totals["physical_calls"] == 3
    assert totals["aborted_calls"] == 2
    assert totals["unknown_usage_calls"] == 2
    assert totals["cost_is_partial"] is True
    assert totals["estimated_cost_usd"] == pytest.approx(0.02)
    assert totals["call_entries"][0]["estimated_cost_usd"] is None
    assert totals["call_entries"][0]["input_tokens"] is None


def test_failed_primary_usage_is_kept_when_fallback_succeeds(harness):
    build, rows, _ = harness
    failure = ProviderError(503, "unavailable", {"input_tokens": 40, "output_tokens": 10, "estimated_cost_usd": 0.01, "model": "failed-primary"})
    provider = build(openai=[failure], anthropic=[response()])
    asyncio.run(provider.call_with_tool(request()))
    assert len(rows) == 2
    totals = spend_ledger.totals()
    assert totals["physical_calls"] == 2
    assert totals["unknown_usage_calls"] == 0
    assert totals["input_tokens"] == 140
    assert totals["estimated_cost_usd"] == pytest.approx(0.03)


def test_an_exhausted_429_leg_surfaces_without_reaching_the_backup(harness):
    """A 429 stays on openai's own leg (C2): once its one retry is spent, the
    leg's own error surfaces directly and anthropic is never dispatched — a
    429 never replays the chain from the primary."""
    build, rows, _ = harness
    provider = build(openai=[ProviderError(429, "rate limit")] * 2, anthropic=[ProviderError(503, "unavailable")] * 2)
    with pytest.raises(ProviderError):
        asyncio.run(provider.call_with_tool(request()))
    assert len(rows) == 2
    assert spend_ledger.totals()["physical_calls"] == 2
    assert spend_ledger.totals()["unknown_usage_calls"] == 2


def test_measured_context_rejection_is_not_a_physical_or_billed_call(harness):
    build, rows, _ = harness
    provider = build(openai=[ContextOverflowError("local preflight", input_tokens=999_999)])
    with pytest.raises(ContextOverflowError):
        asyncio.run(provider.call_with_tool(request()))
    assert rows[0]["outcome"] == "context_overflow"
    totals = spend_ledger.totals()
    assert totals["physical_calls"] == 0
    assert totals["input_tokens"] == 0
    assert totals["unknown_usage_calls"] == 0
    assert totals["cost_is_partial"] is False


def test_checkpoint_replay_is_not_added_to_current_attempt_spend():
    old_calls = spend_ledger._CALLS.set([])
    try:
        replay = SimpleNamespace(replayed=True, input_tokens=123, output_tokens=456, estimated_cost_usd=0.4)
        spend_ledger.record(replay, generation_stage="assess_patient_context")
        assert spend_ledger.totals()["calls"] == 0
    finally:
        spend_ledger._CALLS.reset(old_calls)


def test_open_breaker_skips_the_leaf_without_a_phantom_call(harness, monkeypatch):
    build, rows, events = harness

    class Breaker:
        def __init__(self, name): self.is_open = name == "openai"
        def record_success(self): pass
        def record_failure(self): pass
        def get_status(self): return {"state": "open" if self.is_open else "closed"}

    monkeypatch.setattr(llm_factory, "_breaker_for", Breaker)
    provider = build(openai=[], anthropic=[response()])
    asyncio.run(provider.call_with_tool(request()))
    assert len(rows) == 1
    assert events == [("pending", 0), ("dispatch", "anthropic")]
    assert spend_ledger.totals()["physical_calls"] == 1
    assert provider.get_status_map() == {"openai": {"state": "open"}, "anthropic": {"state": "closed"}}


def test_timeout_keeps_any_usage_attached_before_typing(harness):
    build, rows, _ = harness
    timeout = TimeoutError("deadline")
    timeout.usage = {"input_tokens": 17, "output_tokens": 3, "estimated_cost_usd": 0.004}
    provider = build(openai=[timeout])
    with pytest.raises(TimeoutError):
        asyncio.run(provider.call_with_tool(request()))
    assert rows[0]["outcome"] == "timeout"
    assert rows[0]["usage"]["output_tokens"] == 3
    totals = spend_ledger.totals()
    assert totals["physical_calls"] == 1
    assert totals["unknown_usage_calls"] == 0
    assert totals["estimated_cost_usd"] == pytest.approx(0.004)


def test_truncated_response_keeps_usage_but_is_not_a_completed_checkpoint(harness):
    build, rows, events = harness
    partial = replace(response(), truncated=True)
    provider = build(anthropic=[partial])

    # Returned, not raised, and stamped with the call-ledger row it was recorded as.
    assert asyncio.run(provider.call_with_tool(request())) == replace(partial, physical_call_id=0)

    assert len(rows) == 1
    assert rows[0]["outcome"] == "truncated"
    assert rows[0]["response_json"] == partial.tool_input
    assert rows[0]["usage"]["input_tokens"] == 100
    assert rows[0]["usage"]["output_tokens"] == 20
    assert rows[0]["usage"]["estimated_cost_usd"] == pytest.approx(0.02)
    assert events == [("pending", 0), ("dispatch", "anthropic")]
    totals = spend_ledger.totals()
    assert totals["physical_calls"] == 1
    assert totals["estimated_cost_usd"] == pytest.approx(0.02)
    assert totals["unknown_usage_calls"] == 0
