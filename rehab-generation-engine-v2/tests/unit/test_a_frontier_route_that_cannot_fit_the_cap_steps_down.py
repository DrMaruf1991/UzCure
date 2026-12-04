"""Cost-aware hybrid routing: a route the job cannot afford is replaced before any request (D1).

Fork C D1 / release gate full-1adf018-01: the four-language AUTHOR of a complex
case routes to the frontier tier (gpt-5.6-sol). Its worst-case reservation
($6.51 with ASSESS) exceeds the $5 job cap, so reserve_wire_budget refused it
before sending and the job ended a spend-cap draft; staging only avoided it by
pinning a model. Now the adapter takes the most capable route that fits. Nothing
was sent, so it is a choice of model, not a retry. A pinned model is the
operator's choice and is never replaced; a refusal for anything but cost stands.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from app.features.plan_generation.infrastructure import openai_provider as op
from app.features.plan_generation.infrastructure import wire_spend_budget as wsb
from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
from tests.features.plan_generation.infrastructure.test_openai_responses_structured import (
    _Client,
    _request,
    _response,
)

FRONTIER = op._ROUTING_MODELS["frontier"]
BALANCED = op._ROUTING_MODELS["balanced"]


def _author_request():
    return replace(_request(), generation_stage="author_grounded_rehabilitation_plan", routing_tier="frontier")


def _reservations(monkeypatch, refuse_models: set[str], dimensions=("cost_usd",)):
    seen: list[str] = []

    async def reserve(*, input_tokens, output_tokens, cost_usd, model):
        seen.append(model)
        if model in refuse_models:
            raise wsb.GenerationBudgetExceeded("Generation budget exhausted", list(dimensions))

    monkeypatch.setattr(wsb, "reserve_wire_budget", reserve)
    return seen


def _provider(client, author_model=""):
    return OpenAILLMProvider(client=client, model="gpt-5.5", api_key="synthetic-no-network",
                             rehab_author_model=author_model)


def test_a_frontier_route_refused_for_cost_is_sent_on_the_balanced_route(monkeypatch):
    seen = _reservations(monkeypatch, {FRONTIER})
    client = _Client(_response({"required_value": "ok", "defaulted_list": []}))
    answer = asyncio.run(_provider(client).call_with_tool(_author_request()))
    assert seen == [FRONTIER, BALANCED]
    assert [call["model"] for call in client.responses.calls] == [BALANCED], "one request, on the route that fits"
    assert answer.tier_downgraded_from == FRONTIER


def test_a_route_that_fits_is_not_touched(monkeypatch):
    seen = _reservations(monkeypatch, set())
    client = _Client(_response({"required_value": "ok", "defaulted_list": []}))
    answer = asyncio.run(_provider(client).call_with_tool(_author_request()))
    assert seen == [FRONTIER] and [c["model"] for c in client.responses.calls] == [FRONTIER]
    assert answer.tier_downgraded_from is None


def test_a_pinned_author_model_is_never_replaced(monkeypatch):
    pin = "gpt-6-sol"
    _reservations(monkeypatch, {pin})
    client = _Client(_response({"required_value": "ok", "defaulted_list": []}))
    with pytest.raises(wsb.GenerationBudgetExceeded):
        asyncio.run(_provider(client, author_model=pin).call_with_tool(_author_request()))
    assert client.responses.calls == []


@pytest.mark.parametrize("dimensions", [("output_tokens",), ("cost_usd", "input_tokens")])
def test_a_refusal_that_is_not_only_cost_stands(monkeypatch, dimensions):
    _reservations(monkeypatch, {FRONTIER, BALANCED}, dimensions)
    client = _Client(_response({"required_value": "ok", "defaulted_list": []}))
    with pytest.raises(wsb.GenerationBudgetExceeded):
        asyncio.run(_provider(client).call_with_tool(_author_request()))
    assert client.responses.calls == []


def test_when_no_route_fits_the_job_ends_on_its_cap_with_nothing_sent(monkeypatch):
    seen = _reservations(monkeypatch, {FRONTIER, BALANCED})
    client = _Client(_response({"required_value": "ok", "defaulted_list": []}))
    with pytest.raises(wsb.GenerationBudgetExceeded):
        asyncio.run(_provider(client).call_with_tool(_author_request()))
    assert seen == [FRONTIER, BALANCED] and client.responses.calls == []
