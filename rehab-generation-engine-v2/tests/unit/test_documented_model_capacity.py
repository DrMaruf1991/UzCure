"""Runtime transport regressions for the documented GPT-5.6 context window.

These invoke the actual adapter with a local Responses stand-in. They establish
request preservation and preflight behavior, not account-specific vendor access.
"""
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import context_estimator as ce
from app.features.plan_generation.application.ports import LLMRequest
from app.features.plan_generation.domain.errors import ContextOverflowError
from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
from tests.features.plan_generation.infrastructure.openai_stream_fakes import respond


class ResponsesCapture:
    def __init__(self):
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        return respond(kwargs, SimpleNamespace(
            model=kwargs['model'], status='completed', incomplete_details=None,
            output_text='{"transport":"complete"}',
            usage=SimpleNamespace(input_tokens=ce.count_tokens(kwargs['input']), output_tokens=8,
                                  input_tokens_details=SimpleNamespace(cached_tokens=0)),
        ))


def request(text, tier):
    return LLMRequest(
        system=[{'text': 'Synthetic transport-capacity test; no clinical decision is requested.'}],
        user_message=text,
        tool_schema={'type': 'object', 'properties': {'transport': {'type': 'string'}}, 'required': ['transport']},
        tool_name='transport_capacity_check', max_output_tokens=2048,
        routing_tier=tier, generation_stage='assess_patient_context',
    )


@pytest.mark.asyncio
@pytest.mark.parametrize('tier,model', [('economy', 'gpt-5.6-luna'), ('balanced', 'gpt-5.6-terra'), ('frontier', 'gpt-5.6-sol')])
async def test_routes_preserve_a_complete_request_above_the_retired_context_ceiling(tier, model):
    # Deterministic synthetic transport data, deliberately larger than the old
    # 204k planning ceiling and far below the documented 1.05M context window.
    case = 'Recorded source facts; ' * 60_000 + '\nFINAL SOURCE: complete medication and allergy list preserved.'
    assert 204_000 < ce.count_tokens(case) < 600_000
    capture = ResponsesCapture()
    provider = OpenAILLMProvider(client=SimpleNamespace(responses=capture), api_key='local-test-only', model=model)
    result = await provider.call_with_tool(request(case, tier))
    assert len(capture.calls) == 1
    assert capture.calls[0]['model'] == model
    assert capture.calls[0]['input'] == case
    assert result.tool_input == {'transport': 'complete'}
    assert capture.calls[0]['max_output_tokens'] < 128_000, 'Capacity is not a spending target'


@pytest.mark.asyncio
async def test_true_capacity_overflow_is_detected_before_dispatch_without_tail_truncation():
    capture = ResponsesCapture()
    case = 'source ' * 1_060_000 + 'DO NOT REMOVE THIS TAIL'
    provider = OpenAILLMProvider(client=SimpleNamespace(responses=capture), api_key='local-test-only', model='gpt-5.6-terra')
    with pytest.raises(ContextOverflowError):
        await provider.call_with_tool(request(case, 'balanced'))
    assert not capture.calls
    assert case.endswith('DO NOT REMOVE THIS TAIL')


def test_documented_capacity_does_not_claim_account_access_or_upgrade_unknown_models():
    for model in ('gpt-5.6-luna', 'gpt-5.6-terra', 'gpt-5.6-sol', 'gpt-5.6'):
        limit = ce.limits_for(model)
        assert limit.context_window == 1_050_000
        assert limit.max_output == 128_000
        assert not limit.verified
        assert '2026-09-06' in limit.source
    assert ce.limits_for('unknown-model').context_window == 128_000
