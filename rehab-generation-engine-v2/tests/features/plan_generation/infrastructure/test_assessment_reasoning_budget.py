"""Staging call364: 22,174 declared visible tokens became 63,355 wire tokens.

The model exhausted them in230.530s (only852 reasoning tokens), then retried.
Read-only staging ledger audit2026-09-24:93 completed Luna assessments;
max total10,073, max visible9,557, max reasoning1,195, max share0.259169.
"""

from dataclasses import replace
import pytest
from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
from app.features.plan_generation.application.context_estimator import output_ceiling_for
from tests.features.plan_generation.infrastructure.test_openai_responses_structured import (
    _Client,
    _request,
    _response,
)


@pytest.mark.asyncio
async def test_live_assessment_budget_has_one_model_specific_reasoning_allowance():
    request = replace(
        _request(),
        generation_stage="assess_patient_context",
        routing_tier="economy",
        thinking_effort="medium",
        max_output_tokens=22174,
    )
    client = _Client(_response({"required_value": "ok"}))
    await OpenAILLMProvider(client=client, api_key="test").call_with_tool(request)
    wire = client.responses.kwargs["max_output_tokens"]
    assert wire == 31678
    assert wire > request.max_output_tokens
    assert len(client.responses.calls) == 1


def test_legacy_other_stage_and_unknown_model_profiles_are_unchanged():
    for stage, model in [
        ("verify_complete_artifact", "gpt-5.6-terra"),
        ("assess_patient_context", "unknown-model"),
    ]:
        old = min(63355, 128000 if model != "unknown-model" else 16384)
        assert output_ceiling_for(22174, stage, model, wire_cap=128000) == old


@pytest.mark.parametrize("visible", [9557, 22174, 40000, 80000])
def test_profile_preserves_declared_visible_capacity_and_provider_limit(visible):
    ceiling = output_ceiling_for(
        visible,
        "assess_patient_context",
        "gpt-5.6-luna",
        wire_cap=128000,
        reasoning_effort="medium",
    )
    assert ceiling >= visible and ceiling <= 128000


@pytest.mark.parametrize("effort", ["high", None])
def test_unmeasured_effort_does_not_inherit_the_low_medium_profile(effort):
    assert (
        output_ceiling_for(
            22174,
            "assess_patient_context",
            "gpt-5.6-luna",
            wire_cap=128000,
            reasoning_effort=effort,
        )
        == 63355
    )
