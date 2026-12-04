"""Startup preflight for the OpenAI provider.

WHY. `run_llm_preflight` finds a provider's check via
``getattr(provider, "preflight", None)``. A provider that does not implement it
is INVISIBLE to the boot gate, and a check that never runs is indistinguishable
from a check that passed (the D-03 hole, 2026-07-22).

WHAT IT CHECKS (CF-2, LM-19). The key, and every model the router can send a
request to, through the free model-metadata endpoint. It buys no completion:
the paid one-token ping probed OPENAI_GENERATION_MODEL (a model no routed stage
runs) and its spend reached no ledger.

CONTRACT:
  deterministic config errors -> ok=False, transient=False  -> boot BLOCKED
  upstream wobble             -> ok=False, transient=True   -> boot allowed
"""

import asyncio

import httpx
import openai
import pytest

from app.features.plan_generation.infrastructure import llm_factory
from app.features.plan_generation.infrastructure.openai_provider import (
    OpenAILLMProvider,
    routing_models,
)

_REQ = httpx.Request("GET", "https://api.openai.com/v1/models/x")


def _oai_error(cls, code: int):
    return cls("upstream", response=httpx.Response(code, request=_REQ), body=None)


class _OpenAIClient:
    """Stands in for AsyncOpenAI. `with_options` returns self, matching the SDK."""

    def __init__(self, exc=None):
        self._exc = exc
        self.retrieved: list[str] = []
        self.completions_bought: list[dict] = []
        self.models = self
        self.chat = self

    @property
    def completions(self):
        return self

    def with_options(self, **_kw):
        return self

    async def retrieve(self, model, **_kw):
        self.retrieved.append(model)
        if self._exc is not None:
            raise self._exc
        return object()

    async def create(self, **kwargs):
        self.completions_bought.append(kwargs)
        return object()


def _openai(exc=None, model="gpt-5.5"):
    return OpenAILLMProvider(client=_OpenAIClient(exc), model=model, api_key="test-key")


def run(coro):
    return asyncio.run(coro)


def test_provider_exposes_preflight():
    """THE regression. Without this the boot gate silently skips the provider."""
    assert callable(getattr(OpenAILLMProvider, "preflight", None))


def test_openai_preflight_ok_names_the_routed_models():
    p = _openai()
    pf = run(p.preflight())
    assert pf["ok"] is True
    assert pf["provider"] == "openai"
    assert pf["model"].split(",") == list(dict.fromkeys(routing_models().values()))
    assert p._client.completions_bought == []


@pytest.mark.parametrize(
    "cls,code,expected",
    [
        (openai.AuthenticationError, 401, "auth"),
        (openai.PermissionDeniedError, 403, "auth"),
        (openai.NotFoundError, 404, "model_not_found"),
        (openai.BadRequestError, 400, "bad_request"),
        (openai.UnprocessableEntityError, 422, "bad_request"),
    ],
)
def test_openai_deterministic_errors_block_boot(cls, code, expected):
    pf = run(_openai(_oai_error(cls, code)).preflight())
    assert pf["ok"] is False
    assert pf["transient"] is False, f"{expected} must block boot"
    assert pf["error_type"] == expected


@pytest.mark.parametrize(
    "cls,code",
    [(openai.RateLimitError, 429), (openai.InternalServerError, 500)],
)
def test_openai_upstream_wobble_does_not_block_boot(cls, code):
    pf = run(_openai(_oai_error(cls, code)).preflight())
    assert pf["ok"] is False
    assert pf["transient"] is True, "a 429/5xx must not block a deploy"


def test_openai_unknown_exception_is_transient():
    """An unrecognised failure is not evidence of misconfiguration."""
    pf = run(_openai(RuntimeError("something odd")).preflight())
    assert pf["ok"] is False
    assert pf["transient"] is True
    assert pf["error_type"] == "unknown"


@pytest.mark.parametrize("exc", [Exception("boom"), ValueError("bad"), OSError("socket")])
def test_openai_preflight_never_raises(exc):
    """The boot gate calls this directly; an escaping exception would crash
    startup instead of being classified."""
    pf = run(_openai(exc).preflight())
    assert isinstance(pf, dict)
    assert pf["ok"] is False and pf["transient"] is True


def test_preflight_result_shape_matches_the_gate_contract():
    pf = run(_openai().preflight())
    for key in ("ok", "transient", "provider", "model", "error_type", "message", "latency_ms"):
        assert key in pf, key


@pytest.mark.asyncio
async def test_run_llm_preflight_never_reports_ok_for_a_check_that_did_not_run(monkeypatch):
    """A skipped check must not be indistinguishable from a passed check."""

    class _NoPreflight:
        _model = "gpt-5.6-terra"

    monkeypatch.setattr(llm_factory, "build_llm_provider", lambda: _NoPreflight())
    result = await llm_factory.run_llm_preflight(5.0)
    assert result["ok"] is not True, result
    assert result["transient"] is True, result  # visible, but never blocks boot
    assert result["error_type"] == "preflight_unavailable", result
