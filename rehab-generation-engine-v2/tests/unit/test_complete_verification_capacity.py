"""No paid prefix verification may leave a late clinical claim silently uncovered.

EXACTLY ONE VERIFICATION CALL (owner, 2026-10-09): every claim is judged in one
request or none is sent. A plan whose judgements cannot fit one answer's
visible ceiling stops as a context-capacity draft BEFORE any dispatch - never a
paid prefix of its claims, never a second batch.
"""
import pytest
from tests.unit.test_verification_is_one_call_until_it_overflows import _claims, _pipeline, ConcurrencyProvider
from app.features.plan_generation.application.candidate_budget import CaseSignal
from app.features.plan_generation.application.context_estimator import (
    VERIFY_FIXED_VISIBLE,
    VERIFY_PER_CLAIM_VISIBLE,
)
from app.features.plan_generation.application.pipeline.outcome import LayerCallFailed
from app.features.plan_generation.application.pipeline.verify_support import MAX_VERIFY_VISIBLE_TOKENS

# The most distinct claims one verifier answer can hold (no presentation texts).
ONE_CALL = (MAX_VERIFY_VISIBLE_TOKENS - VERIFY_FIXED_VISIBLE) // VERIFY_PER_CLAIM_VISIBLE
LATE_CRITICAL = 'Stop activity and obtain immediate clinical review for new neurological deterioration.'


@pytest.mark.parametrize('count', [ONE_CALL + 1, 2 * ONE_CALL])
async def test_complete_capacity_refusal_precedes_any_paid_prefix(count):
    provider = ConcurrencyProvider()
    claims = _claims(count)
    claims[-1]['text'] = LATE_CRITICAL
    with pytest.raises(LayerCallFailed) as raised:
        await _pipeline(provider)._verify(statements=claims, assessment={}, pack=[], target_language='en',
            signal=CaseSignal(claim_count=count))
    assert getattr(raised.value.__cause__, 'code', None) == 'VERIFICATION_CAPACITY_EXCEEDED'
    assert provider.requests == []
    assert len(claims) == count and 'neurological' in claims[-1]['text']


async def test_exact_one_call_capacity_covers_late_critical_claim():
    """Was: the exact two-batch capacity covers it. One call does, or none is made."""
    provider = ConcurrencyProvider()
    claims = _claims(ONE_CALL)
    claims[-1]['text'] = LATE_CRITICAL
    verdicts, calls = await _pipeline(provider)._verify(statements=claims, assessment={}, pack=[], target_language='en',
        signal=CaseSignal(claim_count=ONE_CALL))
    assert {row['claim_path'] for row in verdicts} == {row['claim_path'] for row in claims}
    assert len(calls) == 1 and len(provider.requests) == 1


@pytest.mark.parametrize('available', [
    {'translate_plan_presentations': 0, 'verify_plan_presentations': 0},
    {'translate_plan_presentations': 2, 'verify_plan_presentations': 1},
    {'translate_plan_presentations': 3, 'verify_plan_presentations': 0},
])
def test_presentations_never_wait_on_presentation_slots(monkeypatch, available):
    """Was: the presentation preflight checks durable slots, not only completed
    calls. A generation's presentations are derived from its author's and
    verifier's own answers: whatever presentation slots remain, no request is
    made and every language is materialised, none is BUDGET_EXHAUSTED."""
    from app.features.plan_generation.application import dispatch_budget
    from tests.unit.test_plan_presentations import _run
    monkeypatch.setattr(dispatch_budget, 'presentation_operations_available', lambda: available)
    _, views, calls = _run(used=3, remaining=90)
    assert calls == []
    assert all(views['presentations'][lang]['state'] == 'READY' for lang in views['presentations'])


def test_capacity_refusal_cannot_be_abandoned_or_labelled_as_author_failure():
    from types import SimpleNamespace
    from app.features.plan_generation.application.doctor_draft import _layer
    from app.features.plan_generation.application.pipeline.outcome import optional_call_may_be_abandoned
    from app.features.plan_generation.domain.errors import VerificationCapacityExceeded
    from app.features.plan_generation.policy import failure_policy as fp
    exc = LayerCallFailed(fp.decide(fp.FailureKind.CONTEXT_CAPACITY, 'capacity'))
    exc.__cause__ = VerificationCapacityExceeded('capacity')
    from app.features.plan_generation.application.technical_failure import technical_failure_summary
    assert technical_failure_summary(exc)['code'] == 'VERIFICATION_CAPACITY_EXCEEDED'
    assert not optional_call_may_be_abandoned(exc)
    assert _layer(SimpleNamespace(technical_failure={'code':'VERIFICATION_CAPACITY_EXCEEDED'}), None) == 'verify'
