"""A paid answer that reached the ledger is replayed even when its checkpoint never completed.

Adversarial review (2026-10-09) of the D fix: the pipeline's replay probe
recognised only a "complete" checkpoint, while call_with_tool also reconciles a
"pending"/"interrupted" checkpoint whose response reached the call ledger just
before the process died. The deadline gate therefore refused that paid answer
for want of a dispatch reserve. Probe and provider must agree.
"""

import asyncio

from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider


class _Request:
    generation_stage = "assess_patient_context"
    system_prompt = "s"
    user_prompt = "u"
    tool_schema = {}
    model = "m"


class _Checkpoint:
    def __init__(self, state, reconciled):
        self.state, self.reconciled = state, reconciled

    async def read(self, key):
        return self.state

    async def reconcile(self, state):
        return self.reconciled


def probe(state, reconciled):
    provider = CandidateRecoveryProvider(object(), _Checkpoint(state, reconciled))
    return asyncio.run(provider.answers_from_checkpoint(_Request()))


def test_a_pending_checkpoint_whose_answer_reached_the_ledger_is_a_replay():
    for state in ("pending", "interrupted"):
        assert probe({"state": state}, {"state": "complete", "call_id": 7}) is True


def test_a_pending_checkpoint_without_a_ledger_answer_is_not_a_replay():
    # No receipt: the deadline gate still binds the call; nothing is assumed paid.
    for state in ("pending", "interrupted"):
        assert probe({"state": state}, None) is False


def test_complete_failed_and_missing_checkpoints_keep_their_meaning():
    assert probe({"state": "complete"}, None) is True
    assert probe({"state": "failed"}, {"state": "complete"}) is False
    assert probe(None, None) is False
