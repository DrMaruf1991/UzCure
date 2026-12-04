"""Startup preflight for the OpenAI and Gemini providers.

WHY. `run_llm_preflight` finds a provider's check via
``getattr(provider, "preflight", None)``. A provider that does not implement it
is INVISIBLE to the boot gate — and a check that never runs is indistinguishable
from a check that passed. That is the D-03 hole, and it was still open for these
two providers when OpenAI was promoted to primary during the 2026-07-22 incident.
Production /health said, in as many words:

    "primary 'openai' exposes no preflight() — model/key NOT validated at boot"

so the platform came up with nobody having verified the OpenAI model or key.

CONTRACT (shared with the Anthropic provider):
  deterministic config errors -> ok=False, transient=False  -> boot BLOCKED
  upstream wobble             -> ok=False, transient=True   -> boot allowed
"""

import asyncio

import httpx
import openai
import pytest

from app.features.plan_generation.infrastructure.gemini_provider import GeminiLLMProvider
from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider

_REQ = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")


def _oai_error(cls, code: int):
    return cls("upstream", response=httpx.Response(code, request=_REQ), body=None)


class _OpenAIClient:
    """Stands in for AsyncOpenAI. `with_options` returns self, matching the SDK."""

    def __init__(self, exc=None):
        self._exc = exc
        self.calls: list[dict] = []
        self.chat = self

    @property
    def completions(self):
        return self

    def with_options(self, **_kw):
        return self

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self._exc is not None:
            raise self._exc
        return object()


def _openai(exc=None, model="gpt-5.5"):
    return OpenAILLMProvider(client=_OpenAIClient(exc), model=model, api_key="test-key")


def run(coro):
    return asyncio.run(coro)


# ── the D-03 hole, closed ───────────────────────────────────────────────────


@pytest.mark.parametrize("cls", [OpenAILLMProvider, GeminiLLMProvider])
def test_provider_exposes_preflight(cls):
    """THE regression. Without this the boot gate silently skips the provider."""
    assert callable(getattr(cls, "preflight", None)), (
        f"{cls.__name__} has no preflight() — the boot gate cannot validate it"
    )


# ── OpenAI classification ───────────────────────────────────────────────────


def test_openai_preflight_ok():
    pf = run(_openai().preflight())
    assert pf["ok"] is True
    assert pf["provider"] == "openai"
    assert pf["model"] == "gpt-5.5"


def test_openai_preflight_uses_max_completion_tokens_not_max_tokens():
    """gpt-5.x are reasoning models and REJECT the legacy `max_tokens` field, so
    sending it would fail preflight on exactly the model we now run in production."""
    p = _openai()
    run(p.preflight())
    sent = p._client.calls[0]
    assert "max_completion_tokens" in sent
    assert "max_tokens" not in sent
    assert "temperature" not in sent, "reasoning models reject temperature"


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
    """An unrecognised failure is not evidence of misconfiguration, and blocking a
    production boot on a guess is the more expensive mistake."""
    pf = run(_openai(RuntimeError("something odd")).preflight())
    assert pf["ok"] is False
    assert pf["transient"] is True
    assert pf["error_type"] == "unknown"


@pytest.mark.parametrize("exc", [Exception("boom"), ValueError("bad"), OSError("socket")])
def test_openai_preflight_never_raises(exc):
    """The boot gate calls this directly, so an exception escaping here would
    crash startup instead of being classified — the failure mode this whole gate
    is meant to prevent."""
    pf = run(_openai(exc).preflight())
    assert isinstance(pf, dict)
    assert pf["ok"] is False and pf["transient"] is True


# ── Gemini classification ───────────────────────────────────────────────────


class _GeminiClient:
    def __init__(self, exc=None):
        self._exc = exc
        self.aio = self
        self.models = self

    async def generate_content(self, **_kw):
        if self._exc is not None:
            raise self._exc
        return object()


def _gemini(exc=None, model="gemini-2.5-pro"):
    return GeminiLLMProvider(api_key="k", model=model, client=_GeminiClient(exc))


def test_gemini_preflight_ok():
    pf = run(_gemini().preflight())
    assert pf["ok"] is True
    assert pf["provider"] == "gemini"


@pytest.mark.parametrize(
    "msg,expected",
    [
        ("API key not valid. Please pass a valid API key.", "auth"),
        ("PERMISSION_DENIED: caller lacks permission", "auth"),
        ("404 models/gemini-9 is not found for API version v1", "model_not_found"),
        ("model gemini-x is not supported", "model_not_found"),
        ("INVALID_ARGUMENT: bad request payload", "bad_request"),
    ],
)
def test_gemini_deterministic_errors_block_boot(msg, expected):
    pf = run(_gemini(RuntimeError(msg)).preflight())
    assert pf["ok"] is False
    assert pf["transient"] is False
    assert pf["error_type"] == expected


@pytest.mark.parametrize(
    "msg", ["429 RESOURCE_EXHAUSTED", "503 UNAVAILABLE", "connection reset by peer", "weird"]
)
def test_gemini_unclassified_errors_are_transient(msg):
    """Google's SDK has no clean status hierarchy, so classification reads text.
    Anything unrecognised must stay transient — a boot block should never rest on
    a guessed string match."""
    pf = run(_gemini(RuntimeError(msg)).preflight())
    assert pf["ok"] is False
    assert pf["transient"] is True


def test_gemini_preflight_reports_the_configured_model():
    pf = run(_gemini(model="gemini-2.5-flash").preflight())
    assert pf["model"] == "gemini-2.5-flash"


# ── shared shape ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("provider", ["openai", "gemini"])
def test_preflight_result_shape_matches_the_gate_contract(provider):
    """main.py and FallbackLLMProvider read these keys by name; a missing one is a
    silent behaviour change in the boot gate."""
    pf = run((_openai() if provider == "openai" else _gemini()).preflight())
    for key in ("ok", "transient", "provider", "model", "error_type", "message", "latency_ms"):
        assert key in pf, f"{provider} preflight is missing '{key}'"
    assert isinstance(pf["latency_ms"], int)


# ── the 2026-07-22 false-negative ───────────────────────────────────────────
#
# The first version of OpenAI preflight sent max_completion_tokens=1. Measured
# live against gpt-5.5:
#     1 -> HTTP 400 "Could not finish the message because max_tokens or model
#          output limit was reached"
#     8 -> HTTP 200
# A reasoning model spends tokens thinking before emitting anything, so a budget
# of 1 cannot complete. That 400 was classified bad_request -> non-transient ->
# BOOT BLOCKED, marking a perfectly healthy provider misconfigured. Production
# survived only because the chain fell through to Anthropic.


def test_preflight_budget_is_large_enough_for_a_reasoning_model():
    """gpt-5.5 rejects a budget of 1 outright."""
    from app.features.plan_generation.infrastructure.openai_provider import (
        _PREFLIGHT_MAX_TOKENS,
    )

    assert _PREFLIGHT_MAX_TOKENS >= 8, "a reasoning model cannot finish within this budget"
    p = _openai()
    run(p.preflight())
    assert p._client.calls[0]["max_completion_tokens"] >= 8


@pytest.mark.parametrize(
    "msg",
    [
        "Could not finish the message because max_tokens or model output limit was reached.",
        "Error code: 400 - model output limit was reached",
    ],
)
def test_output_limit_400_is_a_pass_not_a_config_error(msg):
    """Hitting the token ceiling proves auth + model resolution succeeded, which
    is the whole question preflight asks. It must never block a boot."""
    err = openai.BadRequestError(msg, response=httpx.Response(400, request=_REQ), body=None)
    pf = run(_openai(err).preflight())
    assert pf["ok"] is True, "an output-limit 400 must not fail preflight"
    assert pf["transient"] is False


def test_a_genuine_bad_request_still_blocks_boot():
    """The rescue above must not swallow real configuration errors."""
    err = openai.BadRequestError(
        "Invalid value for 'model': 'gpt-nonexistent'",
        response=httpx.Response(400, request=_REQ),
        body=None,
    )
    pf = run(_openai(err).preflight())
    assert pf["ok"] is False
    assert pf["transient"] is False
    assert pf["error_type"] == "bad_request"
