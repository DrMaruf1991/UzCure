"""Fast/priority are documented OpenAI aliases; actual downgrade remains visible.

Live evaluation 38fa3502 returned priority for fast and logged mismatch.
https://developers.openai.com/api/docs/guides/fast-mode
"""
import logging
import pytest
from app.features.plan_generation.application.candidate_pipeline import CandidateOutcome, CandidatePipeline, routing_summary
from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
from tests.features.plan_generation.infrastructure.test_service_tier_mismatch_is_named import _fast_request, _stage_response
from tests.features.plan_generation.infrastructure.test_openai_responses_structured import _Client, _response


@pytest.mark.asyncio
async def test_documented_openai_alias_is_not_a_degradation_warning(caplog):
    response = _response({"required_value": "ok"})
    response.service_tier = "priority"
    provider = OpenAILLMProvider(client=_Client(response), api_key="test", model="gpt-5.6-sol", rehab_fast_enabled=True)
    with caplog.at_level(logging.WARNING):
        result = await provider.call_with_tool(_fast_request())
    assert result.provider_observation["requested_service_tier"] == "fast"
    assert result.provider_observation["returned_service_tier"] == "priority"
    assert not any("llm_service_tier_mismatch" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("requested,returned,provider,mismatch", [
    ("fast", "priority", "openai", False),
    ("priority", "fast", "openai", False),
    ("fast", "default", "openai", True),
    ("ultrafast", "priority", "openai", True),
    ("flex", "default", "openai", True),
    ("fast", "priority", "other", True),
])
def test_routing_distinguishes_aliases_from_actual_tier_change(requested, returned, provider, mismatch):
    response = _stage_response(requested_service_tier=requested, returned_service_tier=returned)
    response.provider = provider
    outcome = CandidateOutcome(disposition="PROCEED", artifact=None)
    outcome.calls.append(CandidatePipeline._record("verify_complete_artifact", 0, response))
    record = routing_summary(outcome)
    assert ("service_tier_mismatches" in record) is mismatch
    # Observation is retained verbatim; only classification changes.
    assert outcome.calls[0].service_tier_requested == requested
    assert outcome.calls[0].service_tier_returned == returned
