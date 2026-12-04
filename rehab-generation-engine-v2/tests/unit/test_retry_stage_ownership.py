"""Independent no-network checkpoint ownership challenges."""

import pytest
from tests.features.plan_generation.jobs.test_retry_resumes_from_the_checkpoint import _bench
from tests.unit.test_candidate_durable_recovery import MemoryCheckpoint
from app.features.plan_generation.infrastructure.candidate_checkpoint import reset_for_retry
from app.features.plan_generation.application.generation_condition import LOGICAL_CALL_1


@pytest.mark.asyncio
async def test_readiness_refused_completed_assessment_is_not_replayed(monkeypatch):
    healthy, _, run = _bench(monkeypatch)

    store, steps = MemoryCheckpoint(), []
    assert (await run(healthy, store)).disposition == "PROCEED"
    # Historical completed assessments may predate request-bound source enums.
    # Seed that retained output rather than asking today's schema adapter to
    # accept a newly invalid response before the readiness gate can see it.
    assessment_key = next(
        key for key in store.entries if key.startswith("llm:assess_patient_context:")
    )
    # An invented id OUTSIDE the facts (B2B d4: an invalid fact is dropped and
    # the run goes on; an invented id elsewhere still refuses the answer).
    store.entries[assessment_key]["response"].tool_input["acute_findings"][0]["source_ids"] = [
        "source-never-supplied"
    ]
    before_replay = len(healthy.calls)
    first = await run(healthy, store, steps)
    assert len(healthy.calls) == before_replay
    assert first.failure == "unknown_id_referenced"
    assert steps[-1] == "check_readiness"
    assert all(row.get("state") != "failed" for row in store.entries.values())
    before = len(healthy.calls)
    assert (await run(healthy, store)).failure == first.failure
    assert len(healthy.calls) == before
    document, _, start = reset_for_retry(
        {"entries": store.entries},
        error_code="CANDIDATE_TECHNICAL_FAILURE:unknown_id_referenced",
        progress_step=steps[-1],
    )
    assert start == LOGICAL_CALL_1
    store.entries = document["entries"]
    assert (await run(healthy, store)).disposition == "PROCEED"
    assert [c.stage for c in healthy.calls[before:]].count("assess_patient_context") == 1


@pytest.mark.asyncio
async def test_new_invalid_source_response_is_refused_at_schema_adapter(monkeypatch):
    healthy, _, run = _bench(monkeypatch)

    class WrongSource:
        async def call_with_tool(self, req):
            answer = await healthy.call_with_tool(req)
            answer.tool_input["facts"][0]["source_id"] = "source-never-supplied"
            return answer

    store, steps = MemoryCheckpoint(), []
    result = await run(WrongSource(), store, steps)
    assert result.failure == "invalid_json"
    assert 1 <= len(healthy.calls) <= 2
    assert all(call.stage == "assess_patient_context" for call in healthy.calls)
    assert not any(key.startswith("llm:author_") for key in store.entries)
