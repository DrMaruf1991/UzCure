"""Offline physical-boundary budget probes: no provider HTTP calls."""
import asyncio
import importlib.util

import pytest

from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from tests.unit.test_g0_call_ledger import _schema, _req, _Resp  # noqa: F401


class WireStub:
    calls = 0

    async def call_with_tool(self, request):
        name = 'app.features.plan_generation.infrastructure.wire_spend_budget'
        if importlib.util.find_spec(name):
            module = __import__(name, fromlist=['reserve_wire_budget'])
            await module.reserve_wire_budget(input_tokens=1000, output_tokens=2000,
                                             cost_usd='0.02', model='fixture')
        self.calls += 1
        return _Resp()


@pytest.mark.parametrize('setting,value', [
    ('PLAN_GENERATION_MAX_COST_USD', '0.01'),
    ('PLAN_GENERATION_MAX_INPUT_TOKENS', '999'),
    ('PLAN_GENERATION_MAX_OUTPUT_TOKENS', '1999'),
])
def test_insufficient_budget_refuses_before_dispatch(monkeypatch, setting, value):
    monkeypatch.setenv(setting, value)
    call_ledger.begin('wire-budget-' + setting[-12:], 1)
    stub = WireStub()
    try:
        asyncio.run(RecordingLLMProvider(stub).call_with_tool(_req()))
    except Exception as exc:
        assert getattr(exc, 'code', '') == 'GENERATION_SPEND_CAP_REACHED'
    assert stub.calls == 0, 'The physical request crossed the budget before dispatch'


def test_budget_reservation_survives_unknown_usage_and_context_reset(monkeypatch):
    monkeypatch.setenv('PLAN_GENERATION_MAX_COST_USD', '0.03')
    class TimeoutStub(WireStub):
        async def call_with_tool(self, request):
            await super().call_with_tool(request)
            raise TimeoutError('fixture usage unknown')
    stub = TimeoutStub()
    provider = RecordingLLMProvider(stub)
    call_ledger.begin('wire-budget-recovery', 1)
    with pytest.raises(Exception):
        asyncio.run(provider.call_with_tool(_req()))
    call_ledger.begin('wire-budget-recovery', 2)
    with pytest.raises(Exception):
        asyncio.run(provider.call_with_tool(_req()))
    assert stub.calls == 1, 'Unknown billed work was refunded during recovery'


def test_budget_refusal_does_not_retry_or_failover_when_chained_over_rate_limit():
    from app.features.plan_generation.infrastructure.wire_spend_budget import GenerationSpendCapReached
    from app.features.plan_generation.infrastructure.rate_limit_retry_provider import is_rate_limited
    from app.features.plan_generation.infrastructure.fallback_provider import _failure_disposition_for_request
    from app.features.plan_generation.application.technical_failure import technical_failure_summary
    from app.services.generation_episode import class_for_code, FAILURE_TRANSIENT
    previous = RuntimeError('rate limit fixture')
    previous.status_code = 429
    failure = GenerationSpendCapReached('fixture budget')
    failure.__context__ = previous
    assert not is_rate_limited(failure)
    disposition = _failure_disposition_for_request(failure, _req())
    assert not disposition.failover and not disposition.count_for_breaker
    assert technical_failure_summary(failure)['code'] == 'GENERATION_SPEND_CAP_REACHED'
    assert class_for_code('GENERATION_SPEND_CAP_REACHED') != FAILURE_TRANSIENT


@pytest.mark.parametrize('value', ['NaN', 'Infinity', '-1', 'not-a-number'])
def test_invalid_budget_is_refused_before_dispatch(monkeypatch, value):
    monkeypatch.setenv('PLAN_GENERATION_MAX_COST_USD', value)
    call_ledger.begin('invalid-wire-' + value, 1)
    stub = WireStub()
    with pytest.raises(Exception) as caught:
        asyncio.run(RecordingLLMProvider(stub).call_with_tool(_req()))
    assert caught.value.code == 'GENERATION_SPEND_CAP_REACHED'
    assert stub.calls == 0


def test_predispatch_budget_refusal_records_zero_usage_not_unknown_billing(monkeypatch):
    from app.db.database import SessionLocal
    from app.models.plan_generation_call import PlanGenerationCall
    monkeypatch.setenv('PLAN_GENERATION_MAX_COST_USD', '0')
    job_id = 'wire-budget-no-dispatch-receipt'
    call_ledger.begin(job_id, 1)
    with pytest.raises(Exception):
        asyncio.run(RecordingLLMProvider(WireStub()).call_with_tool(_req()))
    with SessionLocal() as db:
        row = db.query(PlanGenerationCall).filter_by(job_id=job_id).one()
        assert row.input_tokens == 0
        assert row.output_tokens == 0
        assert row.estimated_cost_usd == 0
        assert row.outcome == 'budget_refused'
        from app.features.plan_generation.application.durable_usage import reconcile_durable_usage
        usage = reconcile_durable_usage([{
            'id': row.id, 'stage': row.stage, 'attempt_no': row.attempt_no,
            'outcome': row.outcome, 'input_tokens': row.input_tokens,
            'output_tokens': row.output_tokens, 'estimated_cost_usd': row.estimated_cost_usd,
        }], current={}, attempt_no=1)
        assert usage['physical_calls'] == 0
        assert usage['unknown_usage_calls'] == 0


def test_settled_usage_releases_unused_reservation_but_caps_cannot_increase(monkeypatch):
    monkeypatch.setenv('PLAN_GENERATION_MAX_COST_USD', '0.04')
    job_id = 'wire-budget-stable-cap'
    provider = RecordingLLMProvider(WireStub())
    call_ledger.begin(job_id, 1)
    asyncio.run(provider.call_with_tool(_req()))  # reservation .02, reported .0123
    call_ledger.begin(job_id, 2)
    monkeypatch.setenv('PLAN_GENERATION_MAX_COST_USD', '50')
    asyncio.run(provider.call_with_tool(_req()))  # .0123 + .02 is below original .04
    with pytest.raises(Exception) as caught:
        asyncio.run(provider.call_with_tool(_req()))  # .0246 + .02 exceeds original .04
    assert caught.value.code == 'GENERATION_SPEND_CAP_REACHED'
    assert provider._inner.calls == 2


@pytest.mark.parametrize('ceiling,expected_dispatches', [('0', 0), ('5', 1)])
def test_real_openai_adapter_reserves_final_wire_parameters(monkeypatch, ceiling, expected_dispatches):
    from tests.features.plan_generation.infrastructure.test_openai_responses_structured import _Client, _response, _request
    from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
    from app.db.database import SessionLocal
    from app.models.plan_generation_call import PlanGenerationCall
    monkeypatch.setenv('PLAN_GENERATION_MAX_COST_USD', ceiling)
    client = _Client(_response({'required_value': 'ok', 'defaulted_list': []}))
    adapter = OpenAILLMProvider(client=client, model='gpt-5.5', api_key='fixture-no-network')
    call_ledger.begin('wire-adapter-' + ceiling, 1)
    if expected_dispatches:
        asyncio.run(RecordingLLMProvider(adapter).call_with_tool(_request()))
    else:
        with pytest.raises(Exception) as caught:
            asyncio.run(RecordingLLMProvider(adapter).call_with_tool(_request()))
        assert caught.value.code == 'GENERATION_SPEND_CAP_REACHED'
    assert len(client.responses.calls) == expected_dispatches
    with SessionLocal() as db:
        row = db.query(PlanGenerationCall).filter_by(job_id='wire-adapter-' + ceiling).one()
        if expected_dispatches:
            reservation = row.provider_observation_json['budget_reservation']
            assert int(reservation['output_tokens']) == client.responses.kwargs['max_output_tokens']
            assert row.input_tokens == 3594
        else:
            assert row.outcome == 'budget_refused'
            assert row.input_tokens == row.output_tokens == 0
