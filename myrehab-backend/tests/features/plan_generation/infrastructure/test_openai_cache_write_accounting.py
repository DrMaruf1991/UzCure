"""Actual 2026-09-24 staging provider usage: writes and returned tier were lost."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
from app.features.plan_generation.domain.errors import ToolCallMissingError
from tests.features.plan_generation.infrastructure.test_openai_responses_structured import _Client, _request, _response


@pytest.mark.asyncio
@pytest.mark.parametrize('tier,multiplier', [('priority', 2), ('fast', 2), ('default', 1), (None, 1)])
@pytest.mark.parametrize('incomplete', [False, True])
async def test_real_usage_retains_writes_and_prices_actual_tier(tier, multiplier, incomplete):
    response = _response({'required_value': 'synthetic'})
    response.model = 'gpt-5.6-sol'
    response.service_tier = tier
    response.usage = SimpleNamespace(
        input_tokens=51004, output_tokens=10504,
        input_tokens_details=SimpleNamespace(cached_tokens=0, cache_write_tokens=51001),
        output_tokens_details=SimpleNamespace(reasoning_tokens=2444),
    )
    if incomplete:
        response.status = 'incomplete'
        response.incomplete_details = SimpleNamespace(reason='max_output_tokens')
    client = _Client(response)
    provider = OpenAILLMProvider(client=client, api_key='test')
    request = replace(_request(), routing_tier='frontier')
    expected = (3 * 4 + 51001 * 5 + 10504 * 20) / 1_000_000 * multiplier
    if incomplete:
        with pytest.raises(ToolCallMissingError) as error:
            await provider.call_with_tool(request)
        assert error.value.usage['cache_creation_tokens'] == 51001
        assert error.value.usage['estimated_cost_usd'] == pytest.approx(expected)
        observation = error.value.provider_observation
    else:
        result = await provider.call_with_tool(request)
        assert result.cache_creation_tokens == 51001
        assert result.estimated_cost_usd == pytest.approx(expected)
        observation = result.provider_observation
    assert observation['cache_write_tokens'] == 51001
    assert len(client.responses.calls) == 1


@pytest.mark.asyncio
async def test_missing_write_count_remains_unknown_in_observation():
    response = _response({'required_value': 'synthetic'})
    result = await OpenAILLMProvider(client=_Client(response), api_key='test').call_with_tool(_request())
    assert result.cache_creation_tokens == 0
    assert result.provider_observation['cache_write_tokens'] is None


@pytest.mark.parametrize('written,expected', [(999, 60), (12, 12), (-1, 0), (True, 0), ('12', 0), (None, 0)])
def test_write_count_cannot_overlap_reads_or_accept_malformed_values(written, expected):
    from app.features.plan_generation.infrastructure.openai_provider import cache_write_tokens
    usage = SimpleNamespace(input_tokens=100,
        input_tokens_details=SimpleNamespace(cached_tokens=40, cache_write_tokens=written))
    assert cache_write_tokens(usage) == expected


def test_fast_long_context_applies_both_published_multipliers_once():
    from app.features.plan_generation.infrastructure.openai_provider import _estimate_cost
    # 3 ordinary tokens, 1,000 cached reads, 272,001 writes; all input is inclusive.
    expected = (3 * 16 + 1000 * 1.6 + 272001 * 20 + 100 * 60) / 1_000_000
    assert _estimate_cost('gpt-5.6-sol', 273004, 100, 1000,
        cache_write_tokens=272001, service_tier='priority') == pytest.approx(expected)
