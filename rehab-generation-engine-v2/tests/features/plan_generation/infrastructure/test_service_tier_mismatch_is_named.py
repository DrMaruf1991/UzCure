"""A call served on a tier other than the one requested is named, per call and on the plan.

Actual Fast-to-Standard substitutions must remain observable. The
provider logs WARNING `llm_service_tier_mismatch` and the pipeline's routing
record (`__meta.safety.routing.service_tier_mismatches`) names the call. The
requested tier is not changed.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.candidate_pipeline import (
    CandidateOutcome,
    CandidatePipeline,
    routing_summary,
)
from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
from tests.features.plan_generation.infrastructure.test_openai_responses_structured import (
    _Client,
    _request,
    _response,
)


def _fast_request():
    return replace(_request(), generation_stage="verify_complete_artifact", routing_tier="balanced")


@pytest.mark.asyncio
async def test_a_standard_answer_to_a_fast_request_is_logged_as_a_mismatch(caplog):
    response = _response({"required_value": "ok"})
    response.service_tier = "default"
    client = _Client(response)
    provider = OpenAILLMProvider(
        client=client, api_key="test", model="gpt-5.6-sol", rehab_fast_enabled=True
    )
    with caplog.at_level(
        logging.WARNING, logger="app.features.plan_generation.infrastructure.openai_provider"
    ):
        result = await provider.call_with_tool(_fast_request())
    assert client.responses.kwargs["service_tier"] == "fast", "the requested tier is unchanged"
    assert result.provider_observation["requested_service_tier"] == "fast"
    assert result.provider_observation["returned_service_tier"] == "default"
    lines = [r.getMessage() for r in caplog.records if "llm_service_tier_mismatch" in r.getMessage()]
    assert lines and "requested=fast" in lines[0] and "returned=default" in lines[0]
    # The model named is the one the route table picked for the stage (the
    # constructor's `model` is the default for unrouted stages only).
    assert f"model={client.responses.kwargs['model']}" in lines[0]
    assert "stage=verify_complete_artifact" in lines[0]


@pytest.mark.asyncio
async def test_a_fast_answer_to_a_fast_request_is_not_a_mismatch(caplog):
    response = _response({"required_value": "ok"})
    response.service_tier = "fast"
    provider = OpenAILLMProvider(
        client=_Client(response), api_key="test", model="gpt-5.6-sol", rehab_fast_enabled=True
    )
    with caplog.at_level(logging.WARNING):
        await provider.call_with_tool(_fast_request())
    assert not any("llm_service_tier_mismatch" in r.getMessage() for r in caplog.records)


def _stage_response(**observation):
    return SimpleNamespace(
        input_tokens=10, output_tokens=5, cache_read_tokens=0, latency_ms=100,
        model="gpt-5.6-terra", provider="openai",
        provider_observation={"version": "provider-observation/1", **observation},
    )


def test_the_routing_record_names_the_mismatched_call():
    outcome = CandidateOutcome(disposition="PROCEED", artifact=None)
    outcome.calls.append(CandidatePipeline._record(
        "verify_complete_artifact", 0,
        _stage_response(requested_service_tier="fast", returned_service_tier="default"),
    ))
    outcome.calls.append(CandidatePipeline._record(
        "author_grounded_rehabilitation_plan", 0,
        _stage_response(requested_service_tier="fast", returned_service_tier="fast"),
    ))
    outcome.calls.append(CandidatePipeline._record("assess_patient_context", 0, _stage_response()))
    routing = routing_summary(outcome)
    assert routing["service_tier_mismatches"] == [
        {"operation": "verify_complete_artifact", "model": "gpt-5.6-terra",
         "requested": "fast", "returned": "default"}
    ]
    assert routing["verify_complete_artifact"]["calls"] == 1
    assert routing["complexity_class"] == "simple"


def test_the_routing_record_has_no_mismatch_key_when_every_tier_matched():
    outcome = CandidateOutcome(disposition="PROCEED", artifact=None)
    outcome.calls.append(CandidatePipeline._record(
        "verify_complete_artifact", 0,
        _stage_response(requested_service_tier="fast", returned_service_tier="fast"),
    ))
    assert "service_tier_mismatches" not in routing_summary(outcome)
