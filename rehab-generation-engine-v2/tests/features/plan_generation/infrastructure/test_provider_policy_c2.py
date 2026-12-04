"""C2 / A-DUR-2,3,4: a 429 is sent once (three-call contract) and its Retry-After holds the next dispatch; quota
fails fast; only tier-aware providers are admitted. The failover chain was
deleted with the unadmitted adapters (LM-23): no second provider exists to
fail over to, so a plan is authored by the primary or the job fails closed."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import openai
import pytest

from app.features.plan_generation.application.ports import LLMRequest
from app.features.plan_generation.domain.errors import LLMUpstreamError
from app.features.plan_generation.infrastructure import llm_factory
from app.features.plan_generation.infrastructure.rate_limit_retry_provider import (
    RateLimitRetryLLMProvider,
)


def _oai(cls, status, *, headers=None, message="x"):
    req = httpx.Request("POST", "https://api.openai.com/v1/responses")
    resp = httpx.Response(
        status, request=req, headers=headers or {}, json={"error": {"message": message}}
    )
    return cls(message, response=resp, body=None)


class _Leaf:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    async def call_with_tool(self, req):
        self.calls += 1
        result = self.outcomes.pop(0) if self.outcomes else "ok"
        if isinstance(result, BaseException):
            raise result
        return result


async def _no_sleep(_seconds):
    return None


def _request():
    return LLMRequest(
        system=[],
        user_message="case",
        tool_schema={"type": "object"},
        tool_name="author_grounded_rehabilitation_plan",
        generation_stage="author_grounded_rehabilitation_plan",
        routing_tier="balanced",
    )


def test_a_429_with_retry_after_is_sent_once_and_its_pause_holds_the_next_dispatch():
    """Was: retried once after Retry-After. Three-call contract (owner, 2026-10-09):
    the 429 is never re-sent, and the provider's stated pause is still recorded
    on the shared gate, so the NEXT dispatch through the provider waits for it
    (the gate fix, 4fe449a)."""
    from app.features.plan_generation.infrastructure.rate_limit_retry_provider import RateLimitGate

    gate = RateLimitGate()
    slept = []

    async def sleep(seconds):
        slept.append(seconds)

    leaf = _Leaf(
        _oai(
            openai.RateLimitError, 429, headers={"retry-after": "7"}, message="rate limit reached"
        ),
        "ok",
    )
    with pytest.raises(openai.RateLimitError):
        asyncio.run(RateLimitRetryLLMProvider(leaf, sleep=sleep, gate=gate).call_with_tool(_request()))
    assert leaf.calls == 1 and slept == []
    assert gate.remaining() > 6.0
    # The next dispatch through the same provider waits out the stated pause.
    assert asyncio.run(RateLimitRetryLLMProvider(leaf, sleep=sleep, gate=gate).call_with_tool(_request())) == "ok"
    assert leaf.calls == 2 and slept and slept[0] >= 6.0


def test_a_429_fails_the_leg_on_its_one_dispatch():
    # Three-call contract (owner, 2026-10-09): a 429 is never re-sent. The
    # stage's one call is spent and raised with its cause, however many
    # answers the provider would have given after it.
    leaf = _Leaf(
        _oai(openai.RateLimitError, 429, message="rate limit reached"),
        _oai(openai.RateLimitError, 429, message="rate limit reached"),
        "ok",
    )
    with pytest.raises(openai.RateLimitError):
        asyncio.run(RateLimitRetryLLMProvider(leaf, sleep=_no_sleep).call_with_tool(_request()))
    assert leaf.calls == 1


def test_quota_exhaustion_fails_fast():
    leaf = _Leaf(
        _oai(
            openai.RateLimitError,
            429,
            message="You exceeded your current quota, please check your plan and billing details",
        )
    )
    with pytest.raises(openai.RateLimitError):
        asyncio.run(RateLimitRetryLLMProvider(leaf, sleep=_no_sleep).call_with_tool(_request()))
    assert leaf.calls == 1


def _session(rows):
    class Session:
        def query(self, *a):
            return self

        def filter(self, *a):
            return self

        def order_by(self, *a):
            return self

        def all(self):
            return rows

        def close(self):
            pass

    return Session


def _row(name, model, priority):
    return SimpleNamespace(
        name=name, api_key_encrypted="k", default_model=model, is_enabled=True, priority=priority
    )


def test_providers_that_ignore_routing_tier_are_not_admitted(monkeypatch):
    from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider

    rows = [
        _row("gemini", "gemini-2.5-pro", 0),
        _row("anthropic", "claude-opus-4-8", 1),
        _row("openai", "gpt-5.5", 2),
    ]
    monkeypatch.setattr(llm_factory, "_cache", {})
    monkeypatch.setattr(llm_factory, "_row_preflight", {})
    monkeypatch.setattr(llm_factory, "SessionLocal", _session(rows))
    leaf = llm_factory.build_llm_provider()
    while hasattr(leaf, "_inner"):
        leaf = leaf._inner
    assert isinstance(leaf, OpenAILLMProvider)


def test_a_chain_of_only_tier_ignoring_providers_is_refused(monkeypatch):
    rows = [_row("gemini", "gemini-2.5-pro", 0), _row("anthropic", "claude-opus-4-8", 1)]
    monkeypatch.setattr(llm_factory, "_cache", {})
    monkeypatch.setattr(llm_factory, "_row_preflight", {})
    monkeypatch.setattr(llm_factory, "SessionLocal", _session(rows))
    with pytest.raises(LLMUpstreamError):
        llm_factory.build_llm_provider()
