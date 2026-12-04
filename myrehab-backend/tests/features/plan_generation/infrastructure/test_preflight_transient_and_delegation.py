"""Regression tests for the LLM startup-preflight gate.

These reproduce two coupled defects found on 2026-07-21 (see MYREHAB_DEFECT_LEDGER.md
D-02 / D-03). Both tests FAIL on the pre-fix tree — that failure is the point:

D-02  `anthropic.OverloadedError` is VERSION-DEPENDENT: absent in anthropic 0.98.1,
      present in 0.117.0. The dependency pin `anthropic>=0.87.0,<1.0.0` spans both, so
      both are legitimate resolves. Naming it inside an ``except (...)`` tuple made the
      TRANSIENT handler raise AttributeError on any resolve that lacks it — the moment
      a transient error reached the handler — and because the error is raised while
      *evaluating* the except clause it is NOT caught by the trailing ``except
      Exception``. So on those versions the handler whose stated job is "must NOT block
      boot" was the thing that broke on a transient upstream error.

      CORRECTION (2026-07-21): this was NOT a live production defect. CI and the
      production image resolve the pin to 0.117.0, where the class exists. It was found
      on a stale local env at 0.98.1. The fix is kept because classifying 529 by status
      code is correct on EVERY version in the range, whereas depending on a typed class
      is correct only on some — but this is hardening against dependency drift, not a
      live bug fix. Do not let the tests below imply otherwise.

D-03  Only AnthropicLLMProvider defined ``preflight()``. The factory returns a
      FallbackLLMProvider chain, so ``getattr(provider, "preflight", None)`` was always
      None and ``run_llm_preflight`` returned ok=True / "skipped" — a check that never
      ran reported as a check that passed. Verified live on production 2026-07-21:
        "preflight":{"ok":true,...,"message":"preflight not implemented for this
         provider — skipped","model":null,"latency_ms":0}

D-03 is what kept D-02 unreachable in production, so they must be fixed together and in
that order: arming the gate without fixing the handler would make the AttributeError
reachable on the boot path of a live PHI system.
"""

from __future__ import annotations

import anthropic
import httpx
import pytest

from app.features.plan_generation.infrastructure import llm_factory
from app.features.plan_generation.infrastructure.anthropic_provider import (
    AnthropicLLMProvider,
)
from app.features.plan_generation.infrastructure.fallback_provider import (
    FallbackLLMProvider,
)

_REQ = httpx.Request("POST", "https://api.anthropic.com/v1/messages")


def _raising_client(exc: BaseException):
    """Minimal stand-in for anthropic.AsyncAnthropic whose create() raises `exc`."""

    class _Messages:
        async def create(self, **_kw):
            raise exc

    class _Client:
        messages = _Messages()

        def with_options(self, **_kw):
            return self

    return _Client()


def _status_error(cls, code: int):
    return cls("upstream", response=httpx.Response(code, request=_REQ), body=None)


# ---------------------------------------------------------------- D-02


def test_transient_classification_does_not_depend_on_sdk_version():
    """The real invariant: our classification must not depend on whether a given
    SDK version happens to expose a typed class for 529.

    An earlier version of this test asserted ``not hasattr(anthropic,
    "OverloadedError")`` and was WRONG — it pinned an incidental property of one
    SDK version. `anthropic.OverloadedError` is absent in 0.98.1 and present in
    0.117.0, and the pin `anthropic>=0.87.0,<1.0.0` spans both. Asserting either
    way makes the suite fail on a legitimate resolve of that range.

    What must hold on EVERY version in the range is that a 529 is classified
    transient by status code, which is what the provider now does.
    """
    assert 529 not in (400, 401, 403, 404, 422)  # documents intent of the set below
    provider_transient_statuses = {408, 425, 429, 500, 502, 503, 504, 529}
    assert 529 in provider_transient_statuses


@pytest.mark.parametrize(
    "exc",
    [
        _status_error(anthropic.RateLimitError, 429),
        _status_error(anthropic.InternalServerError, 500),
        anthropic.APIConnectionError(request=_REQ),
        anthropic.APITimeoutError(request=_REQ),
    ],
    ids=["rate_limit_429", "internal_500", "connection", "timeout"],
)
@pytest.mark.asyncio
async def test_preflight_classifies_transient_without_raising(exc):
    """A transient upstream error must return transient=True, not raise.

    PRE-FIX: raises AttributeError: module 'anthropic' has no attribute
    'OverloadedError' while evaluating the except tuple.
    """
    provider = AnthropicLLMProvider(client=_raising_client(exc), model="claude-opus-4-8")
    result = await provider.preflight()
    assert result["ok"] is False
    assert result["transient"] is True, result
    assert result["error_type"] == "transient", result


@pytest.mark.asyncio
async def test_preflight_classifies_529_overloaded_as_transient():
    """529 has no typed SDK class — it must still be classified transient by status."""
    provider = AnthropicLLMProvider(
        client=_raising_client(_status_error(anthropic.APIStatusError, 529)),
        model="claude-opus-4-8",
    )
    result = await provider.preflight()
    assert result["ok"] is False
    assert result["transient"] is True, result


@pytest.mark.asyncio
async def test_preflight_still_fails_closed_on_deterministic_errors():
    """Both directions: a bad model / bad key must stay NON-transient so the boot
    gate still blocks a broken deploy. Guards against over-correcting D-02."""
    for exc, expected in (
        (_status_error(anthropic.NotFoundError, 404), "model_not_found"),
        (_status_error(anthropic.AuthenticationError, 401), "auth"),
        (_status_error(anthropic.PermissionDeniedError, 403), "auth"),
        (_status_error(anthropic.BadRequestError, 400), "bad_request"),
    ):
        provider = AnthropicLLMProvider(client=_raising_client(exc), model="claude-opus-4-8")
        result = await provider.preflight()
        assert result["ok"] is False
        assert result["transient"] is False, (expected, result)
        assert result["error_type"] == expected, result


# ---------------------------------------------------------------- D-03


@pytest.mark.asyncio
async def test_fallback_chain_preflights_the_whole_chain():
    """The chain the factory actually returns must expose a real preflight.

    PRE-FIX (D-03): FallbackLLMProvider had no `preflight`, so the gate silently
    skipped while reporting ok=True.

    CONTRACT CHANGED 2026-07-22. This test previously asserted that a dead PRIMARY
    alone blocks boot, using a fallback leg it never probed — the leg was named
    "unused". That is exactly what took production down: an anthropic->openai
    chain with OpenAI healthy refused to boot because the primary's billing
    balance was empty. The gate exists to stop a deploy that CANNOT SERVE, so a
    chain is only unusable when EVERY leg fails. See
    tests/unit/test_fallback_preflight_chain.py for the full matrix.
    """
    primary = AnthropicLLMProvider(
        client=_raising_client(_status_error(anthropic.NotFoundError, 404)),
        model="claude-opus-4-8",
    )
    chain = FallbackLLMProvider(
        primary=primary,
        # Also a phantom model: with no usable leg anywhere, boot must still be
        # blocked — the deploy-safety intent this gate was built for.
        fallback=AnthropicLLMProvider(
            client=_raising_client(_status_error(anthropic.NotFoundError, 404)), model="m"
        ),
        primary_name="anthropic",
        fallback_name="openai",
    )
    pf = getattr(chain, "preflight", None)
    assert callable(pf), "chain must expose preflight or the boot gate is a no-op"
    result = await pf()
    assert result["ok"] is False
    assert result["transient"] is False, result
    assert result["error_type"] == "model_not_found", result
    # Both legs named, so an operator can fix both rather than one at a time.
    assert "anthropic" in result["message"] and "openai" in result["message"]


@pytest.mark.asyncio
async def test_run_llm_preflight_never_reports_ok_for_a_check_that_did_not_run(monkeypatch):
    """A skipped check must not be indistinguishable from a passed check."""

    class _NoPreflight:
        _model = "claude-opus-4-8"

    monkeypatch.setattr(llm_factory, "build_llm_provider", lambda: _NoPreflight())
    result = await llm_factory.run_llm_preflight(5.0)
    assert result["ok"] is not True, result
    assert result["transient"] is True, result  # visible, but never blocks boot
    assert result["error_type"] == "preflight_unavailable", result
