"""Startup LLM preflight tests.

The preflight makes a 1-token call against the CONFIGURED model + key so a
misconfiguration (phantom model like `claude-sonnet-4-8`, or a bad/revoked key)
is caught at boot instead of during a doctor's real generation. These tests
lock the classification contract the startup gate depends on:

  - success                       -> ok=True
  - 404 model-not-found           -> ok=False, transient=False  (fail the boot)
  - 401/403 auth                  -> ok=False, transient=False  (fail the boot)
  - 400/422 bad request           -> ok=False, transient=False  (fail the boot)
  - 429/5xx/overload/timeout/net  -> ok=False, transient=True   (do NOT block boot)
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import anthropic
import httpx
import pytest

from app.features.plan_generation.infrastructure.anthropic_provider import (
    AnthropicLLMProvider,
)


def _resp(status: int) -> httpx.Response:
    return httpx.Response(
        status_code=status,
        request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"),
    )


def _provider_raising(exc: Exception | None) -> AnthropicLLMProvider:
    """Provider whose one-token preflight call raises `exc` (or succeeds)."""
    client = MagicMock()
    # with_options(...) returns a client copy; keep it the same mock.
    client.with_options = MagicMock(return_value=client)
    client.messages = MagicMock()
    if exc is None:
        client.messages.create = AsyncMock(return_value=MagicMock())
    else:
        client.messages.create = AsyncMock(side_effect=exc)
    return AnthropicLLMProvider(client=client, model="claude-opus-4-8", api_key="k")


@pytest.mark.asyncio
async def test_preflight_success():
    pf = await _provider_raising(None).preflight()
    assert pf["ok"] is True
    assert pf["transient"] is False
    assert pf["model"] == "claude-opus-4-8"
    assert pf["provider"] == "anthropic"
    assert pf["error_type"] is None


@pytest.mark.asyncio
async def test_preflight_model_not_found_is_deterministic():
    # THE outage: a well-formed but non-existent model → 404 → must fail the boot.
    exc = anthropic.NotFoundError(
        message="model: claude-sonnet-4-8", response=_resp(404), body=None
    )
    pf = await _provider_raising(exc).preflight()
    assert pf["ok"] is False
    assert pf["transient"] is False  # deterministic → boot must fail in prod
    assert pf["error_type"] == "model_not_found"


@pytest.mark.asyncio
async def test_preflight_auth_error_is_deterministic():
    exc = anthropic.AuthenticationError(message="invalid x-api-key", response=_resp(401), body=None)
    pf = await _provider_raising(exc).preflight()
    assert pf["ok"] is False
    assert pf["transient"] is False
    assert pf["error_type"] == "auth"


@pytest.mark.asyncio
async def test_preflight_bad_request_is_deterministic():
    exc = anthropic.BadRequestError(message="malformed model", response=_resp(400), body=None)
    pf = await _provider_raising(exc).preflight()
    assert pf["ok"] is False
    assert pf["transient"] is False
    assert pf["error_type"] == "bad_request"


@pytest.mark.asyncio
async def test_preflight_overloaded_is_transient():
    # A transient upstream error must NOT block boot (would down a healthy app
    # during an Anthropic blip).
    exc = anthropic.InternalServerError(message="overloaded", response=_resp(529), body=None)
    pf = await _provider_raising(exc).preflight()
    assert pf["ok"] is False
    assert pf["transient"] is True
    assert pf["error_type"] == "transient"


@pytest.mark.asyncio
async def test_preflight_timeout_is_transient():
    exc = anthropic.APITimeoutError(request=httpx.Request("POST", "https://x"))
    pf = await _provider_raising(exc).preflight()
    assert pf["ok"] is False
    assert pf["transient"] is True


@pytest.mark.asyncio
async def test_run_preflight_provider_without_method_is_visible_but_not_blocking(
    monkeypatch,
):
    # A provider that doesn't implement preflight() must not block boot — but it
    # must ALSO not report ok=True, which is the fail-open this test used to pin.
    # It previously asserted ok is True, so a check that never ran was
    # indistinguishable from a check that passed; that is precisely what shipped
    # to production (verified live 2026-07-21: "preflight not implemented for
    # this provider — skipped"). See MYREHAB_DEFECT_LEDGER D-03.
    #
    # The original INTENT ("must not block boot") is preserved and now asserted
    # directly via transient=True, which is what main.py keys the boot gate on.
    from app.features.plan_generation.infrastructure import llm_factory

    monkeypatch.setattr(llm_factory, "build_llm_provider", lambda: object())
    pf = await llm_factory.run_llm_preflight(5.0)
    assert pf["ok"] is False
    assert pf["transient"] is True  # never blocks boot
    assert pf["error_type"] == "preflight_unavailable"


@pytest.mark.asyncio
async def test_run_preflight_provider_build_failure_is_transient(monkeypatch):
    # A provider-BUILD failure (e.g. DB blip reading llm_provider_configs) is
    # infrastructure, NOT a model/key misconfig — it must be transient so it
    # never blocks boot.
    from app.features.plan_generation.infrastructure import llm_factory

    def _boom():
        raise RuntimeError("no such table: llm_provider_configs")

    monkeypatch.setattr(llm_factory, "build_llm_provider", _boom)
    pf = await llm_factory.run_llm_preflight(5.0)
    assert pf["ok"] is False
    assert pf["transient"] is True
    assert pf["error_type"] == "provider_init"


@pytest.mark.asyncio
async def test_lifespan_skips_preflight_under_pytest_even_in_production(monkeypatch):
    # REGRESSION for the CI failure: with is_production True during a pytest run
    # the startup lifespan must SKIP the preflight (no API call, no boot block),
    # because tests build the app on a schema without llm_provider_configs and
    # with a placeholder key.
    from app.core.config import get_settings
    from fastapi.testclient import TestClient
    import app.main as main_mod

    monkeypatch.setattr(type(get_settings()), "is_production", property(lambda self: True))
    with TestClient(main_mod.app):
        pf = main_mod.app.state.llm_preflight
    assert pf.get("error_type") in ("skipped", "disabled"), pf
    assert pf.get("ok") is None  # never made a call, never blocked boot
