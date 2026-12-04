"""A dispatch made after a doctor's retry reconciles only against the ledger
rows of the retry's episode, and the retry keeps no unfinished dispatch of the
old one (program C5, P2-T5 fix rounds 1-2, review Important 2 and N1)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.features.plan_generation.application.call_ledger import prompt_sha
from app.features.plan_generation.application.candidate_recovery import (
    CandidateRecoveryProvider, PendingDispatchUnresolved,
)
from app.models.plan_generation_call import PlanGenerationCall
from tests.features.plan_generation.jobs.test_a_retry_resets_the_layer_that_decided_the_failure import (
    A,
    JOB,
    V,
    W,
    checkpoint,
    dispatches,
    fail,
    retry_and_claim,
    seed_running_job,
    stage_request,
)
from tests.unit.test_candidate_durable_recovery import (
    SCHEMA,
    SequenceProvider,
    no_sleep,
    response,
)


def _pending(stage: str, sha: str) -> dict:
    return {"state": "pending", "attempts": 1, "prompt_sha": sha, "stage": stage, "schema": SCHEMA}


def _ledger_row(factory, stage: str, sha: str, outcome: str, answer: dict | None = None) -> int:
    with factory() as db:
        row = PlanGenerationCall(
            job_id=JOB, stage=stage, prompt_sha=sha, outcome=outcome, response_json=answer
        )
        db.add(row)
        db.commit()
        return row.id


async def test_an_interrupted_re_authoring_never_reconciles_to_the_refused_plan(factory):
    seed_running_job(factory)
    author = stage_request(W)
    sha = prompt_sha(author)
    key = f"llm:{W}:{sha}"
    assert await dispatches(A) == 1
    # Episode 1: the authored plan the verifier refused, answered from the ledger.
    refused = _ledger_row(factory, W, sha, "completed", {"facts": ["REFUSED PLAN"]})
    await checkpoint().write(key, {**_pending(W, sha), "state": "complete", "call_id": refused})
    fail(factory, error_code="CANDIDATE_TECHNICAL_FAILURE:claim_unverified", progress_step=V)
    await retry_and_claim(factory)

    # Episode 2: the fresh author dispatch goes out with the SAME prompt (layer 1
    # and the snapshots were kept), and the worker dies mid-call.
    await checkpoint().write(key, _pending(W, sha))
    new_call = _ledger_row(factory, W, sha, "pending")

    # The re-claim resumes the pending record.
    provider = SequenceProvider(replace(response(), tool_input={"facts": ["NEW PLAN"]}))
    with pytest.raises(PendingDispatchUnresolved):
        await CandidateRecoveryProvider(provider, checkpoint(), sleep=no_sleep).call_with_tool(author)
    assert len(provider.requests)==0, "Neither the refused old plan nor a new purchase settles uncertainty"
    with factory() as db:
        current=db.get(PlanGenerationCall,new_call)
        current.outcome="completed"
        current.response_json={"facts":["NEW PLAN"]}
        db.commit()
    answer=await CandidateRecoveryProvider(provider,checkpoint(),sleep=no_sleep).call_with_tool(author)
    assert answer.replayed and len(provider.requests)==0
    assert answer.tool_input=={"facts":["NEW PLAN"]}



async def test_a_confirmed_late_sibling_survives_retry_of_the_known_failed_batch(factory,monkeypatch):
    # Exact late receipt proof keeps completed batch B while known failed A resets.
    from types import SimpleNamespace
    monkeypatch.setattr("app.features.plan_generation.infrastructure.configured_policy.load_configured_policy",
                        lambda:SimpleNamespace(policy_hash=lambda:"policy"))
    seed_running_job(factory)
    for stage in (A, W):
        assert await dispatches(stage) == 1
    # Episode 1: verification batch B completed on the ledger, but the worker
    # died before the checkpoint said so; batch A timed out through its retry.
    batch_b = stage_request(V, "batch B")
    sha_b = prompt_sha(batch_b)
    await checkpoint().write(f"llm:{V}:{sha_b}", _pending(V, sha_b))
    _ledger_row(factory, V, sha_b, "completed", {"facts": ["EPISODE 1 VERDICTS"]})
    assert await dispatches(V, TimeoutError("batch A"), TimeoutError("batch A again")) == 2
    fail(factory, error_code="LLM_TIMEOUT", progress_step=V)

    _meta, entries = await retry_and_claim(factory)
    assert entries[f"llm:{V}:{sha_b}"]["state"]=="complete"
    provider = SequenceProvider(replace(response(), tool_input={"facts": ["FRESH VERDICTS"]}))
    answer = await CandidateRecoveryProvider(provider, checkpoint(), sleep=no_sleep).call_with_tool(
        batch_b
    )
    assert len(provider.requests)==0 and answer.replayed
    assert answer.tool_input=={"facts":["EPISODE 1 VERDICTS"]}
