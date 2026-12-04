"""A scoped verifier retains the same output capacity at the real adapter boundary."""
from dataclasses import replace

import pytest

from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
from tests.features.plan_generation.infrastructure.test_openai_responses_structured import (
    _Client,
    _request,
    _response,
)


@pytest.mark.asyncio
async def test_recheck_has_same_transport_capacity_as_initial_verifier():
    ceilings = {}
    for stage in ("verify_complete_artifact", "recheck_repaired_artifact_paths"):
        client = _Client(_response({"required_value": "ok", "defaulted_list": []}))
        provider = OpenAILLMProvider(client=client, model="gpt-5.5", api_key="test")
        request = replace(_request(), generation_stage=stage, max_output_tokens=16384,
                          technical_attempt_limit=1)
        await provider.call_with_tool(request)
        assert len(client.responses.calls) == 1
        ceilings[stage] = client.responses.kwargs["max_output_tokens"]
    assert ceilings["verify_complete_artifact"] > 24576
    assert ceilings["recheck_repaired_artifact_paths"] == ceilings["verify_complete_artifact"]
