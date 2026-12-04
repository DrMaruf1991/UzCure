"""Read-only evidence can pause without losing completed clinical stages."""

import asyncio
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import dispatch_budget
from app.features.plan_generation.application.dispatch_budget import CandidateJobBudgetBoundary
from app.features.plan_generation.application.ports import EvidenceQuery
from app.features.plan_generation.infrastructure.candidate_checkpoint import (
    CheckpointEvidenceRetriever,
)
from tests.unit.test_candidate_durable_recovery import MemoryCheckpoint


# HX CS-10: the outer guard used to be 0.25 s around a lease boundary 0.01 s
# away, so under full-suite load a stalled event loop let the guard fire first
# (TimeoutError instead of CandidateJobBudgetBoundary): a race between two
# wall clocks, not a behaviour. The guard only stops a hang; the boundary is
# what is asserted, so the guard is generous and the load is reproduced below.
_HANG_GUARD_SECONDS = 10.0


class _SlowCheckpoint(MemoryCheckpoint):
    """A checkpoint read that stalls, as one does under full-suite load."""

    stall_seconds = 0.0

    async def read(self, key):
        await asyncio.sleep(self.stall_seconds)
        return await super().read(key)


@pytest.mark.asyncio
@pytest.mark.parametrize("stall_seconds", [0.0, 0.3])
async def test_readonly_retrieval_stops_before_watchdog_then_resumes_same_snapshot(stall_seconds):
    calls = []
    blocked = True

    async def retrieve(query):
        calls.append(query.query_id)
        if query.query_id == "Q2" and blocked:
            await asyncio.Event().wait()
        return []

    store = _SlowCheckpoint()
    wrapper = CheckpointEvidenceRetriever(SimpleNamespace(retrieve=retrieve), store)
    first, second = (
        EvidenceQuery(condition="stroke", query_id="Q1"),
        EvidenceQuery(condition="stroke", query_id="Q2"),
    )
    await wrapper.retrieve(first)
    store.stall_seconds = stall_seconds
    wrapper._job_deadline = dispatch_budget.time.monotonic() + 15.01
    with pytest.raises(CandidateJobBudgetBoundary):
        await asyncio.wait_for(wrapper.retrieve(second), _HANG_GUARD_SECONDS)
    assert len(store.entries) == 1  # interrupted read is never cached as zero hits
    store.stall_seconds = 0.0
    blocked = False
    resumed = CheckpointEvidenceRetriever(SimpleNamespace(retrieve=retrieve), store)
    await resumed.retrieve(first)
    await resumed.retrieve(second)
    # The paused read may have started (no stall) or been refused before it
    # started (the stall consumed the lease); either way Q1 is replayed from
    # its snapshot and Q2 is read again once, then snapshotted.
    expected = ["Q1", "Q2", "Q2"] if stall_seconds == 0 else ["Q1", "Q2"]
    assert calls == expected
    assert len(store.entries) == 2


@pytest.mark.asyncio
async def test_completed_readonly_snapshot_replays_even_after_lease_expires():
    calls = []

    async def retrieve(query):
        calls.append(query.query_id)
        return []

    wrapper = CheckpointEvidenceRetriever(SimpleNamespace(retrieve=retrieve), MemoryCheckpoint())
    query = EvidenceQuery(condition="stroke", query_id="Q1")
    await wrapper.retrieve(query)
    wrapper._job_deadline = dispatch_budget.time.monotonic() - 1
    assert await wrapper.retrieve(query) == []
    assert calls == ["Q1"]


@pytest.mark.asyncio
async def test_source_own_timeout_is_not_falsely_a_worker_lease_boundary():
    async def retrieve(query):
        raise TimeoutError("source transport timeout")

    wrapper = CheckpointEvidenceRetriever(
        SimpleNamespace(retrieve=retrieve),
        MemoryCheckpoint(),
        job_deadline_monotonic=dispatch_budget.time.monotonic() + 120,
    )
    with pytest.raises(TimeoutError, match="source transport timeout"):
        await wrapper.retrieve(EvidenceQuery(condition="stroke", query_id="Q1"))


def test_optional_assessment_nulls_restore_to_omission_before_raw_validation():
    from app.features.plan_generation.application.llm_functions import (
        PATIENT_CONTEXT_ASSESSMENT_SCHEMA,
    )
    from app.features.plan_generation.infrastructure.openai_provider import (
        _restore_strict_optional_omissions,
    )
    from app.features.plan_generation.policy.failure_policy import schema_violations
    from tests.bench.schema_double import synthesise

    raw = synthesise(PATIENT_CONTEXT_ASSESSMENT_SCHEMA)
    raw.update(registry_targeting=None)
    restored = _restore_strict_optional_omissions(raw, PATIENT_CONTEXT_ASSESSMENT_SCHEMA)
    assert "registry_targeting" not in restored
    # evidence_queries is required (P1-T4): retained, not restored to omission.
    assert "evidence_queries" in restored
    assert schema_violations(restored, PATIENT_CONTEXT_ASSESSMENT_SCHEMA) == []
