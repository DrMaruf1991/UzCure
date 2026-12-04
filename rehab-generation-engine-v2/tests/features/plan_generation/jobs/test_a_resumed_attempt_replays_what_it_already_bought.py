"""A resumed attempt replays every completed stage, whatever time remains.

The submission deadline gates PHYSICAL dispatch. A checkpointed answer costs no
provider second and no spend, so no stage's reserve may refuse it: staging job
05d9d0e9 (2026-10-09) had its paid Assess replay refused with 153 s left
(candidate_pipeline `_call` bound the deadline before the checkpoint was read),
and the doctor was told the plan hit a processing limit.

Real worker, real pipeline, real checkpoint and call ledger over SQLite; the
provider is the offline schema double, the clock virtual. Under the three-call
contract (owner, 2026-10-09) a failed request is never re-bought, so the one
path to a resumed attempt is a restart: attempt 1 is killed (SIGKILL: nothing
after it runs) after Assess, evidence and Author completed and before Verify
was dispatched; orphan recovery requeues the job; attempt 2 resumes with
`remaining` seconds left - below the reserve of the stage named - and must
replay every completed stage with zero provider calls, dispatch only Verify,
and deliver the plan.
"""

from __future__ import annotations

import pytest

from datetime import timedelta

from app.features.plan_generation.application import dispatch_budget as db_
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from tests.features.plan_generation.jobs import test_an_ai_service_outage_waits_and_resumes as outage

RESERVE = db_.GENERATION_FINALIZATION_RESERVE_SECONDS + db_.MIN_PROVIDER_CALL_SECONDS


class ProcessKilled(BaseException):
    """SIGKILL of the worker process: no handler, no terminal write runs."""


class KilledBeforeDispatch:
    """The worker's provider, killed as it is about to dispatch `stage`."""

    def __init__(self, inner, stage):
        self.inner, self.stage = inner, stage

    async def call_with_tool(self, req):
        if str(req.generation_stage) == self.stage:
            raise ProcessKilled(self.stage)
        return await self.inner.call_with_tool(req)


async def killed_then_recovered(monkeypatch, db, leaf, job_id, stage):
    """Attempt 1 dies before dispatching `stage`; the lease goes stale and
    orphan recovery requeues the job; the next attempt gets the real provider."""
    from app.features.plan_generation.jobs import recovery
    from app.features.plan_generation.jobs.identity import HEARTBEAT_STALE_SECONDS
    from app.models.plan_generation_job import PlanGenerationJob

    monkeypatch.setattr(
        outage.worker, "build_llm_provider", lambda: KilledBeforeDispatch(RecordingLLMProvider(leaf), stage)
    )
    with pytest.raises(ProcessKilled):
        await outage.attempt(job_id)
    with db.factory() as s:
        row = s.get(PlanGenerationJob, job_id)
        assert (row.status, row.progress_step) == ("running", stage), (row.status, row.progress_step)
        row.heartbeat_at -= timedelta(seconds=HEARTBEAT_STALE_SECONDS + 10)
        s.commit()
    with db.factory() as s:
        result = recovery.recover_orphaned_jobs(s, schedule=lambda *a: None, statuses=("running",))
    assert result.resumed == [job_id] and not result.failed, result
    monkeypatch.setattr(outage.worker, "build_llm_provider", lambda: RecordingLLMProvider(leaf))
    return outage.state(db.factory, job_id)


@pytest.mark.parametrize(
    "below",
    [
        "assess_patient_context",  # needs 140 + 15 s to dispatch
        "evidence_retrieval",  # needs 130 + 5 s for a search window
        "author_grounded_rehabilitation_plan",  # needs 40 + 15 s to dispatch
    ],
)
async def test_every_completed_stage_is_replayed_below_its_own_reserve(monkeypatch, tmp_path, below):
    db, leaf, clock = outage.wire(monkeypatch, tmp_path)
    outage.seed(db.factory, "resume")
    first = await killed_then_recovered(monkeypatch, db, leaf, "resume", "verify_complete_artifact")
    assert first.status == "queued", (first.status, first.error, first.events)
    assert outage.completed_per_stage(first) == {
        "assess_patient_context": 1, "author_grounded_rehabilitation_plan": 1, "verify_complete_artifact": 0,
    }, first.calls

    # Resume with one second less than the named stage would need to dispatch,
    # and still enough for Verify (its own 10 s + 5 s finalization).
    stage_needs = {
        "assess_patient_context": db_.STAGE_RESERVE_SECONDS["assess_patient_context"] + RESERVE,
        "evidence_retrieval": db_.STAGE_RESERVE_SECONDS["evidence_retrieval"]
        + db_.GENERATION_FINALIZATION_RESERVE_SECONDS,
        "author_grounded_rehabilitation_plan": db_.STAGE_RESERVE_SECONDS["author_grounded_rehabilitation_plan"]
        + RESERVE,
    }
    remaining = stage_needs[below] - 1.0
    clock.now += (first.deadline - clock.wall()).total_seconds() - remaining
    answered_before = list(leaf.answered)

    await outage.attempt("resume")
    final = outage.state(db.factory, "resume")
    outage.assert_never_failed(final)
    assert final.status == "succeeded", (final.error, final.events)
    # The completed stages were read back, never bought again; only Verify was sent.
    assert leaf.answered[len(answered_before):] == ["verify_complete_artifact"], leaf.answered
    # PHYSICAL CALLS, FROM THE WRITE-AHEAD LEDGER: the resume reserved exactly one
    # request (Verify) and none for any stage already bought.
    added = final.calls[len(first.calls):]
    assert added == [("verify_complete_artifact", "completed")], added
    assert [c for c in final.calls if c[0] in ("assess_patient_context", "author_grounded_rehabilitation_plan")] == [
        ("assess_patient_context", "completed"), ("author_grounded_rehabilitation_plan", "completed")], final.calls
    assert outage.completed_per_stage(final) == {
        "assess_patient_context": 1, "author_grounded_rehabilitation_plan": 1, "verify_complete_artifact": 1,
    }, final.calls
    # A plan, not a draft.
    assert (final.result["__meta"]["artifact"] or {}).get("delivery") != "DOCTOR_DRAFT"
    assert final.result["phases"], final.result.get("abstention_reason")


async def test_a_stage_never_completed_is_still_refused_when_time_cannot_fund_it(monkeypatch, tmp_path):
    """The other direction: the deadline still refuses a real dispatch."""
    db, leaf, clock = outage.wire(monkeypatch, tmp_path)
    outage.seed(db.factory, "unfunded")
    first = await killed_then_recovered(
        monkeypatch, db, leaf, "unfunded", "author_grounded_rehabilitation_plan"
    )
    assert first.status == "queued", first.events
    assert first.calls == [("assess_patient_context", "completed")], first.calls
    # Enough to replay Assess and the evidence, not enough to buy Author (55 s).
    clock.now += (first.deadline - clock.wall()).total_seconds() - 50.0
    answered_before = list(leaf.answered)
    await outage.attempt("unfunded")
    final = outage.state(db.factory, "unfunded")
    outage.assert_never_failed(final)
    assert leaf.answered[len(answered_before):] == [], leaf.answered
    assert final.calls == first.calls, "no request reserved for a stage the time cannot fund"
    assert final.status == "succeeded" and final.result["phases"] == []
    assert final.result["__meta"]["artifact"]["draft"]["technical_code"] == "GENERATION_DEADLINE_REACHED"
