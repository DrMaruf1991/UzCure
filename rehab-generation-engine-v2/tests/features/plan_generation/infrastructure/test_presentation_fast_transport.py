"""Configured rehab transport applies to presentations without changing models."""
from dataclasses import replace
from decimal import Decimal

import pytest

from app.features.plan_generation.application.plan_presentations import TRANSLATE_STAGE, VERIFY_STAGE
from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
from app.features.plan_generation.infrastructure import wire_spend_budget
from tests.features.plan_generation.infrastructure.test_openai_responses_structured import (
    _Client, _request, _response,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", [TRANSLATE_STAGE, VERIFY_STAGE])
async def test_configured_fast_applies_to_both_presentation_operations_and_reserves_its_price(monkeypatch, stage):
    reservations = []

    async def reserve(**kwargs):
        reservations.append(kwargs)

    monkeypatch.setattr(wire_spend_budget, "reserve_wire_budget", reserve)
    request = replace(_request(), generation_stage=stage, routing_tier="balanced",
                      thinking_effort="low", technical_attempt_limit=1)
    wires = []
    for enabled in (False, True):
        client = _Client(_response({"required_value": "ok"}))
        result = await OpenAILLMProvider(client=client, api_key="test", author_fast_enabled=False,
                                        rehab_fast_enabled=enabled).call_with_tool(request)
        assert len(client.responses.calls) == 1
        wires.append(dict(client.responses.kwargs))
        assert result.provider_observation["requested_service_tier_state"] == ("explicit" if enabled else "omitted")
    assert wires[1].pop("service_tier") == "fast"
    assert wires[0] == wires[1]
    assert wires[0]["model"] == "gpt-5.6-terra"
    assert reservations[0]["output_tokens"] == reservations[1]["output_tokens"]
    assert Decimal(reservations[1]["cost_usd"]) == Decimal(reservations[0]["cost_usd"]) * 2
