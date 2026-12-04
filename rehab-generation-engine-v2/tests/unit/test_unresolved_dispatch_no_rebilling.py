"""An unknown paid outcome is not permission to buy the same stage again."""
import asyncio
import json
from dataclasses import replace

import pytest

from app.features.plan_generation.application.candidate_recovery import (
    CandidateRecoveryProvider,
    PendingDispatchUnresolved,
)
from app.features.plan_generation.application.call_ledger import prompt_sha
from tests.unit.test_candidate_durable_recovery import (
    MemoryCheckpoint, SequenceProvider, request, response,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("language,word", [
    ("en", "rehabilitation"), ("ru", "реабилитация"),
    ("uz", "reabilitatsiya"), ("uz-Cyrl", "реабилитация"),
])
@pytest.mark.parametrize("stage", [
    "assess_patient_context", "author_grounded_rehabilitation_plan",
    "verify_complete_artifact",
])
async def test_unknown_dispatch_never_rebills_and_late_receipt_can_resume(language, word, stage):
    case = " ".join([word] * 899 + ["TAIL_FACT"])
    req = replace(request(), generation_stage=stage,
                  user_message=json.dumps({"case": case, "language": language}, ensure_ascii=False))
    store = MemoryCheckpoint()
    vendor = SequenceProvider(asyncio.CancelledError(), response())
    with pytest.raises(asyncio.CancelledError):
        await CandidateRecoveryProvider(vendor, store).call_with_tool(req)
    preserved = await store.read(next(iter(store.entries)))
    for _ in range(3):
        with pytest.raises(PendingDispatchUnresolved):
            await CandidateRecoveryProvider(vendor, store).call_with_tool(req)
        assert len(vendor.requests) == 1
        assert await store.read(next(iter(store.entries))) == preserved
    assert json.loads(vendor.requests[0].user_message)["case"] == case
    store.reconciled = {**preserved, "state": "complete", "response": response()}
    answer = await CandidateRecoveryProvider(vendor, store).call_with_tool(req)
    assert answer.replayed and answer.estimated_cost_usd == 0
    assert answer.tool_input == response().tool_input
    assert len(vendor.requests) == 1


@pytest.mark.asyncio
async def test_legacy_interrupted_marker_also_requires_receipt():
    req = request()
    store, vendor = MemoryCheckpoint(), SequenceProvider(response())
    key = "llm:" + req.generation_stage + ":" + prompt_sha(req)
    marker = {"state": "interrupted", "attempts": 0, "redispatched": 1,
              "stage": req.generation_stage, "prompt_sha": prompt_sha(req)}
    await store.write(key, marker)
    with pytest.raises(PendingDispatchUnresolved):
        await CandidateRecoveryProvider(vendor, store).call_with_tool(req)
    assert vendor.requests == [] and await store.read(key) == marker


@pytest.mark.parametrize("marker", ["pending", "interrupted"])
@pytest.mark.parametrize("failure", ["JOB_TIMEOUT", "STALE_ABANDONED", "PROCESS_RESTART", "CANDIDATE_DISPATCH_UNRESOLVED"])
def test_manual_retry_preserves_uncertain_receipt_identity(marker, failure):
    from app.features.plan_generation.infrastructure.candidate_checkpoint import reset_for_retry
    document = {"entries": {
        "llm:assess_patient_context:done": {"state": "complete", "call_id": 12},
        "llm:author_grounded_rehabilitation_plan:uncertain": {
            "state": marker, "attempts": 1, "episode_floor": 12,
            "prompt_sha": "immutable-prompt", "stage": "author_grounded_rehabilitation_plan",
        },
    }}
    kept, erased, reset_from = reset_for_retry(document, error_code=failure,
                                             progress_step="author_grounded_rehabilitation_plan")
    assert kept == document and erased == [] and reset_from is None
