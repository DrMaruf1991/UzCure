"""Accepted stream loss must use durable reconciliation, never an in-process rebuy."""
import time
from dataclasses import replace
import pytest
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider, PendingDispatchUnresolved
from app.features.plan_generation.application.ports import LLMRequest, LLMResponse
from app.features.plan_generation.domain.errors import LLMTimeoutError

class Checkpoint:
    def __init__(self): self.rows = {}; self.receipt = None
    async def read(self, key): return self.rows.get(key)
    async def write(self, key, record): self.rows[key] = dict(record)
    async def reconcile(self, record): return self.receipt
    async def dispatched(self, record): return True
    async def completed(self, record, answer): return {**record, 'state': 'complete', 'response': answer}
    async def response(self, record): return replace(record['response'], replayed=True)

class Provider:
    def __init__(self, ceiling=False): self.calls = 0; self.ceiling = ceiling
    async def call_with_tool(self, request):
        self.calls += 1
        if self.calls > 1: return answer()
        error = LLMTimeoutError('stream lost', stage='verify_complete_artifact', elapsed_s=.01)
        error.deadline_ceiling_reached = self.ceiling
        error.provider_observation = {'version': 'provider-observation/1', 'provider_request_id': 'req_accepted_fixture', 'stream_end': 'none', 'stream_output_chars': 42}
        raise error

def answer(): return LLMResponse({}, '', 0, 0, 0, 0, 0, 'fixture', 0)
async def no_sleep(_): pass

def request():
    return LLMRequest([], '{}', {'type': 'object'}, 'fixture', deadline_s=10, generation_stage='verify_complete_artifact')

@pytest.mark.asyncio
@pytest.mark.parametrize('ceiling', [False, True])
async def test_accepted_timeout_stays_pending_and_restart_does_not_redispatch(ceiling):
    cp, provider = Checkpoint(), Provider(ceiling)
    for _ in range(2):
        recovery = CandidateRecoveryProvider(provider, cp, sleep=no_sleep, generation_deadline_monotonic=time.monotonic()+240)
        with pytest.raises(PendingDispatchUnresolved): await recovery.call_with_tool(request())
    assert provider.calls == 1
    record = next(v for k,v in cp.rows.items() if k.startswith('llm:'))
    assert record['state'] == 'pending'
    assert record['outcome_unknown'] is True

@pytest.mark.asyncio
async def test_late_durable_receipt_is_reused_without_new_provider_call():
    cp, provider = Checkpoint(), Provider()
    recovery = CandidateRecoveryProvider(provider, cp, sleep=no_sleep, generation_deadline_monotonic=time.monotonic()+240)
    with pytest.raises(PendingDispatchUnresolved): await recovery.call_with_tool(request())
    record = next(iter(cp.rows.values()))
    cp.receipt = {**record, 'state': 'complete', 'response': answer()}
    result = await recovery.call_with_tool(request())
    assert result.replayed
    assert provider.calls == 1
