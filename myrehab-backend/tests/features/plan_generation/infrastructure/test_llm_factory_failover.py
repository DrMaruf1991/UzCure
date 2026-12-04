"""Failover chain assembly (owner decision 2026-07-01 reversed 2026-07-07).

`_build_from_db` used to return the primary provider ONLY. It now folds the
enabled provider rows into a nested `FallbackLLMProvider` so a primary failure
that means the provider is DOWN (a timeout, a 5xx, or no connection — C2)
fails over to the next provider. A 429, a quota, an account or model fault,
and malformed output all stay on their own leg instead of failing over. These
tests pin the chain shape and the fail-over-vs-stays-on-its-leg behavior
without a DB.
"""

from __future__ import annotations

import asyncio
import pytest

from app.features.plan_generation.infrastructure.fallback_provider import (
    FallbackLLMProvider,
)
from app.features.plan_generation.application.ports import LLMRequest
from app.features.plan_generation.domain.errors import LLMUpstreamError, ToolCallMissingError
from app.features.plan_generation.infrastructure.llm_factory import _chain_with_fallback


class _Leaf:
    """Async LLMProvider stand-in that returns a tagged response or raises."""

    def __init__(self, name, exc=None):
        self.name = name
        self.exc = exc
        self.calls = 0

    async def call_with_tool(self, req):
        self.calls += 1
        if self.exc is not None:
            raise self.exc
        return f"resp:{self.name}"


# Exception names matched by FallbackLLMProvider._RETRYABLE_NAMES (by class name).
class RateLimitError(Exception):  # transient — 429
    pass


class APITimeoutError(Exception):  # transient — the Uzbek 90s case
    pass


class BadRequestError(Exception):  # non-transient — 4xx, must NOT fail over
    pass


class ProviderBadRequestError(Exception):
    def __init__(self, message: str, *, status_code: int, body: dict):
        super().__init__(message)
        self.status_code = status_code
        self.body = body


class InternalServerError(Exception):  # a provider that is down: 5xx
    status_code = 503


class RateLimitedOn429(Exception):  # stays on its leg: not down (C2)
    status_code = 429


class _FakeBreaker:
    def __init__(self):
        self.failures = 0
        self.successes = 0
        self.is_open = False

    def record_failure(self):
        self.failures += 1

    def record_success(self):
        self.successes += 1

    def get_status(self):
        return {"failures": self.failures}


def test_two_provider_chain_shape():
    a, o = _Leaf("anthropic"), _Leaf("openai")
    chain = _chain_with_fallback([("anthropic", a), ("openai", o)])
    assert isinstance(chain, FallbackLLMProvider)
    assert chain._primary is a and chain._fallback is o
    assert chain._primary_breaker is not None
    assert chain._fallback_breaker is not None  # fallback is a leaf


def test_three_provider_chain_is_nested():
    a, o, g = _Leaf("anthropic"), _Leaf("openai"), _Leaf("gemini")
    chain = _chain_with_fallback([("anthropic", a), ("openai", o), ("gemini", g)])
    assert chain._primary is a
    assert isinstance(chain._fallback, FallbackLLMProvider)  # A -> Fallback(O -> G)
    assert chain._fallback._primary is o and chain._fallback._fallback is g
    assert chain._fallback_breaker is None  # fallback is a nested Fallback, not a leaf


def test_fails_over_on_transient_primary_error():
    primary = _Leaf("anthropic", exc=InternalServerError("503"))
    backup = _Leaf("openai")
    chain = _chain_with_fallback([("anthropic", primary), ("openai", backup)])
    resp = asyncio.run(chain.call_with_tool(req=object()))
    assert resp == "resp:openai"  # backup authored the plan
    assert primary.calls == 1 and backup.calls == 1


def test_fails_over_on_timeout():
    primary = _Leaf("anthropic", exc=APITimeoutError("slow"))
    backup = _Leaf("openai")
    chain = _chain_with_fallback([("anthropic", primary), ("openai", backup)])
    assert asyncio.run(chain.call_with_tool(req=object())) == "resp:openai"


def test_all_provider_capacity_failures_surface_as_upstream_unavailable():
    # Unique breaker names keep this intentional three-leg outage isolated from
    # the process-global breaker registry used by the remaining chain tests.
    openai = _Leaf("capacity-openai", exc=InternalServerError("503"))
    anthropic = _Leaf("capacity-anthropic", exc=InternalServerError("503"))
    gemini = _Leaf("capacity-gemini", exc=InternalServerError("503"))
    chain = _chain_with_fallback(
        [
            ("capacity-openai", openai),
            ("capacity-anthropic", anthropic),
            ("capacity-gemini", gemini),
        ]
    )

    with pytest.raises(LLMUpstreamError, match="No configured generation provider"):
        asyncio.run(chain.call_with_tool(req=_request(force_tool=True)))
    assert (openai.calls, anthropic.calls, gemini.calls) == (1, 1, 1)


def test_does_not_fail_over_on_nonretryable_error():
    primary = _Leaf("anthropic", exc=BadRequestError("400"))
    backup = _Leaf("openai")
    chain = _chain_with_fallback([("anthropic", primary), ("openai", backup)])
    try:
        asyncio.run(chain.call_with_tool(req=object()))
        raise AssertionError("expected BadRequestError to propagate")
    except BadRequestError:
        pass
    assert backup.calls == 0  # backup never touched on a permanent error


def _request(*, force_tool: bool) -> LLMRequest:
    return LLMRequest(
        system=[],
        user_message="case",
        tool_schema={"type": "object"},
        tool_name="submit_clinical_safety_interpretation",
        force_tool=force_tool,
    )


def test_a_forced_tool_contract_violation_stays_on_its_leg():
    """A provider that ignores an explicitly forced tool cannot serve this request.

    Live staging reproduction, 2026-08-28: OpenAI returned HTTP 200 for the
    forced clinical-safety tool request but emitted no tool call. The provider
    raised ToolCallMissingError. Under C2 this stays on its leg — a backup
    provider does not re-pay the same forced-contract work.
    """
    primary = _Leaf("openai", exc=ToolCallMissingError("HTTP 200 without tool call"))
    backup = _Leaf("anthropic")
    chain = _chain_with_fallback([("openai", primary), ("anthropic", backup)])

    with pytest.raises(ToolCallMissingError):
        asyncio.run(chain.call_with_tool(req=_request(force_tool=True)))
    assert primary.calls == 1 and backup.calls == 0


def test_unforced_missing_tool_remains_for_use_case_recovery():
    """Auto-tool misses belong to the use case's forced retry, not provider failover."""
    primary = _Leaf("anthropic", exc=ToolCallMissingError("auto tool was skipped"))
    backup = _Leaf("openai")
    chain = _chain_with_fallback([("anthropic", primary), ("openai", backup)])

    try:
        asyncio.run(chain.call_with_tool(req=_request(force_tool=False)))
        raise AssertionError("expected ToolCallMissingError to propagate")
    except ToolCallMissingError:
        pass
    assert backup.calls == 0


def test_a_contract_miss_stops_the_chain_before_any_backup():
    """Exact staging root: OpenAI contract miss. Under C2 this stays on its leg.

    A forced-tool contract miss is provider-local capacity, not health, so the
    chain must not advance and re-pay the same forced-contract work elsewhere.
    """
    openai = _Leaf("openai", exc=ToolCallMissingError("forced response contract absent"))
    anthropic = _Leaf(
        "anthropic",
        exc=ProviderBadRequestError(
            "Your credit balance is too low to access the Anthropic API",
            status_code=400,
            body={
                "error": {"type": "invalid_request_error", "message": "credit balance is too low"}
            },
        ),
    )
    gemini = _Leaf("gemini")
    chain = _chain_with_fallback([("openai", openai), ("anthropic", anthropic), ("gemini", gemini)])

    with pytest.raises(ToolCallMissingError):
        asyncio.run(chain.call_with_tool(req=_request(force_tool=True)))
    assert (openai.calls, anthropic.calls, gemini.calls) == (1, 0, 0)


def test_request_schema_400_stops_three_leg_chain():
    malformed = ProviderBadRequestError(
        "Invalid schema: required must include every property",
        status_code=400,
        body={"error": {"type": "invalid_request_error", "message": "invalid JSON schema"}},
    )
    openai, anthropic, gemini = _Leaf("openai", exc=malformed), _Leaf("anthropic"), _Leaf("gemini")
    chain = _chain_with_fallback([("openai", openai), ("anthropic", anthropic), ("gemini", gemini)])

    with pytest.raises(ProviderBadRequestError):
        asyncio.run(chain.call_with_tool(req=_request(force_tool=True)))
    assert (openai.calls, anthropic.calls, gemini.calls) == (1, 0, 0)


def test_a_429_on_the_backup_leg_does_not_open_its_breaker():
    """A 429 stays on its leg and must not count toward that leg's breaker
    either: the primary already skips recording for the identical failure
    shape (`call_with_tool`'s `if not disposition.failover: raise`, before any
    `record_failure()`); `_call_fallback` must match it, or an inner-primary
    breaker opened by 429s alone would start skipping a healthy leg."""
    primary = _Leaf("anthropic", exc=InternalServerError("503"))  # a real outage: fails over
    backup = _Leaf("openai", exc=RateLimitedOn429("rate limit"))
    primary_breaker, fallback_breaker = _FakeBreaker(), _FakeBreaker()
    chain = FallbackLLMProvider(
        primary=primary,
        fallback=backup,
        primary_name="anthropic",
        fallback_name="openai",
        primary_breaker=primary_breaker,
        fallback_breaker=fallback_breaker,
    )

    with pytest.raises(RateLimitedOn429):
        asyncio.run(chain.call_with_tool(req=_request(force_tool=True)))

    assert primary_breaker.failures == 1  # the plain 5xx is a real health signal
    assert fallback_breaker.failures == 0  # the 429 must not open this leg's breaker
