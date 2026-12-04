"""Transport-only switch justified by four retained live authoring measurements."""
from dataclasses import replace

import pytest

from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
from tests.features.plan_generation.infrastructure.test_openai_responses_structured import (
    _Client, _request, _response,
)


@pytest.mark.asyncio
@pytest.mark.parametrize('language', ['en', 'ru', 'uz', 'uz-cyrl'])
@pytest.mark.parametrize('route', ['balanced', 'frontier'])
async def test_author_fast_changes_only_transport_tier(language, route):
    request = replace(_request(), generation_stage='author_grounded_rehabilitation_plan',
                      routing_tier=route, user_message=f'{{"target_language":"{language}"}}')
    wires = []
    for enabled in (False, True):
        client = _Client(_response({'required_value': 'ok'}))
        provider = OpenAILLMProvider(client=client, api_key='test', author_fast_enabled=enabled)
        result = await provider.call_with_tool(request)
        assert len(client.responses.calls) == 1
        wires.append(dict(client.responses.kwargs))
        assert result.provider_observation['requested_service_tier_state'] == ('explicit' if enabled else 'omitted')
    assert wires[1].pop('service_tier') == 'fast'
    assert wires[0] == wires[1]


@pytest.mark.asyncio
@pytest.mark.parametrize('stage', ['assess_patient_context', 'verify_complete_artifact',
                                 'repair_rejected_artifact_paths', 'recheck_repaired_artifact_paths',
                                 'clinical_interpretation'])
async def test_fast_switch_does_not_change_other_stages(stage):
    client = _Client(_response({'required_value': 'ok'}))
    provider = OpenAILLMProvider(client=client, api_key='test', author_fast_enabled=True)
    await provider.call_with_tool(replace(_request(), generation_stage=stage))
    assert 'service_tier' not in client.responses.kwargs


@pytest.mark.asyncio
async def test_unmeasured_model_does_not_receive_fast():
    client = _Client(_response({'required_value': 'ok'}))
    provider = OpenAILLMProvider(client=client, api_key='test', model='gpt-5.5', author_fast_enabled=True)
    await provider.call_with_tool(replace(_request(), routing_tier=None,
        generation_stage='author_grounded_rehabilitation_plan'))
    assert 'service_tier' not in client.responses.kwargs


@pytest.mark.asyncio
@pytest.mark.parametrize('stage', ['assess_patient_context', 'author_grounded_rehabilitation_plan', 'verify_complete_artifact', 'repair_rejected_artifact_paths', 'recheck_repaired_artifact_paths'])
@pytest.mark.parametrize('language', ['en', 'ru', 'uz', 'uz-cyrl'])
async def test_all_three_layers_change_transport_only(stage, language):
    request = replace(_request(), generation_stage=stage, user_message=language)
    wires = []
    for enabled in (False, True):
        client = _Client(_response({'required_value': 'ok'}))
        await OpenAILLMProvider(client=client, api_key='test', author_fast_enabled=False,
            rehab_fast_enabled=enabled).call_with_tool(request)
        assert len(client.responses.calls) == 1
        wires.append(dict(client.responses.kwargs))
    assert wires[1].pop('service_tier') == 'fast'
    assert wires[0] == wires[1]


@pytest.mark.asyncio
@pytest.mark.parametrize('stage', ['clinical_interpretation', 'legacy_generation'])
async def test_general_fast_flag_preserves_unmeasured_stages(stage):
    client = _Client(_response({'required_value': 'ok'}))
    await OpenAILLMProvider(client=client, api_key='test', rehab_fast_enabled=True).call_with_tool(
        replace(_request(), generation_stage=stage))
    assert 'service_tier' not in client.responses.kwargs
