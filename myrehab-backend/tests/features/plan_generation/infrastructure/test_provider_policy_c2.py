"""C2 / A-DUR-2,3,4: fail over only when a provider is down; retry a 429 once on
its own leg after Retry-After; never re-send malformed or truncated output to
another provider; quota fails fast; only tier-aware providers are admitted."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import openai
import pytest

from app.features.plan_generation.application.ports import LLMRequest
from app.features.plan_generation.domain.errors import LLMUpstreamError, ToolCallMissingError
from app.features.plan_generation.infrastructure import llm_factory
from app.features.plan_generation.infrastructure.llm_factory import _chain_with_fallback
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
        force_tool=True,
        generation_stage="author_grounded_rehabilitation_plan",
        routing_tier="balanced",
    )


def _chain(primary, backup, names):
    return _chain_with_fallback([(names[0], primary), (names[1], backup)])


def test_a_5xx_fails_over_to_the_next_admitted_provider():
    primary, backup = _Leaf(_oai(openai.InternalServerError, 503)), _Leaf("resp:backup")
    chain = _chain(primary, backup, ("c2-5xx-a", "c2-5xx-b"))
    assert asyncio.run(chain.call_with_tool(_request())) == "resp:backup"
    assert (primary.calls, backup.calls) == (1, 1)


def test_a_connection_failure_fails_over():
    req = httpx.Request("POST", "https://api.openai.com/v1/responses")
    primary, backup = _Leaf(openai.APIConnectionError(request=req)), _Leaf("resp:backup")
    chain = _chain(primary, backup, ("c2-conn-a", "c2-conn-b"))
    assert asyncio.run(chain.call_with_tool(_request())) == "resp:backup"


@pytest.mark.parametrize(
    "failure",
    [
        ToolCallMissingError("strict output absent"),
        ToolCallMissingError("ceiling", code="LLM_TRUNCATED"),
    ],
    ids=["malformed", "truncated"],
)
def test_malformed_or_truncated_output_is_never_resent_to_another_provider(failure):
    primary, backup = _Leaf(failure), _Leaf("resp:backup")
    with pytest.raises(ToolCallMissingError):
        asyncio.run(_chain(primary, backup, ("c2-mal-a", "c2-mal-b")).call_with_tool(_request()))
    assert backup.calls == 0


@pytest.mark.parametrize(
    "cls,status",
    [
        (openai.AuthenticationError, 401),
        (openai.PermissionDeniedError, 403),
        (openai.NotFoundError, 404),
        (openai.RateLimitError, 429),
    ],
)
def test_account_and_rate_limit_failures_do_not_fail_over(cls, status):
    primary, backup = _Leaf(_oai(cls, status)), _Leaf("resp:backup")
    with pytest.raises(cls):
        asyncio.run(
            _chain(primary, backup, (f"c2-{status}-a", f"c2-{status}-b")).call_with_tool(_request())
        )
    assert backup.calls == 0


def test_a_429_is_retried_once_on_its_own_leg_after_retry_after():
    slept = []

    async def sleep(seconds):
        slept.append(seconds)

    leaf = _Leaf(
        _oai(
            openai.RateLimitError, 429, headers={"retry-after": "7"}, message="rate limit reached"
        ),
        "ok",
    )
    assert (
        asyncio.run(RateLimitRetryLLMProvider(leaf, sleep=sleep).call_with_tool(_request())) == "ok"
    )
    assert leaf.calls == 2
    assert slept == [7.0]


def test_a_second_429_fails_the_leg_without_a_third_attempt():
    leaf = _Leaf(
        _oai(openai.RateLimitError, 429, message="rate limit reached"),
        _oai(openai.RateLimitError, 429, message="rate limit reached"),
        "ok",
    )
    with pytest.raises(openai.RateLimitError):
        asyncio.run(RateLimitRetryLLMProvider(leaf, sleep=_no_sleep).call_with_tool(_request()))
    assert leaf.calls == 2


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


def test_a_429_retry_never_replays_the_leg_that_already_failed_over():
    primary = _Leaf(_oai(openai.InternalServerError, 503))
    backup = _Leaf(_oai(openai.RateLimitError, 429, message="rate limit reached"), "resp:backup")
    chain = _chain(
        RateLimitRetryLLMProvider(primary, sleep=_no_sleep),
        RateLimitRetryLLMProvider(backup, sleep=_no_sleep),
        ("c2-replay-a", "c2-replay-b"),
    )
    assert asyncio.run(chain.call_with_tool(_request())) == "resp:backup"
    assert (primary.calls, backup.calls) == (1, 2)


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
