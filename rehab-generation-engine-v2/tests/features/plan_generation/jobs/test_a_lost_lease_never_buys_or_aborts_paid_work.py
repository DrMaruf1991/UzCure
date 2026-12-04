"""A run that lost its lease buys nothing new and aborts nothing already paid.

Two ledger rows, one invariant, both driven through the real worker, the real
SqlJobRepo and the real write-ahead call ledger over SQLite, with recorded
provider answers (real_worker_harness):

* HX C-C2 Gap1. `report()` and the heartbeat swallow database errors, so a
  displaced run whose database is the thing that failed never learns it was
  displaced. What bounds its spend is the reservation fence: every physical
  request first reserves a ledger row under `claim_is_current(exclusive=True)`
  (call_recorder._insert_pending), so a displaced claim dispatches nothing.

* HX R6-02. A lease lost while a request is on the wire used to CANCEL that
  request: the heartbeat cancelled its own run. The answer was billed and
  would have been replayable by the job's next owner, who instead found a
  `pending` reservation it may never buy again. The request now lands and its
  receipt is finalised by the reservation holder; the run stops at the next
  reservation.
"""

from __future__ import annotations

import asyncio

from sqlalchemy.exc import OperationalError

from app.features.plan_generation.jobs import worker
from app.models.plan_generation_job import PlanGenerationJob
from tests.features.plan_generation.jobs.real_worker_harness import (  # noqa: F401
    PAYLOAD,
    RecordedLeaf,
    call_rows,
    good_outcome,
    job_row,
    patch_pipeline,
    real_db,
    request,
    seed_job,
)


def _displace(factory, job_id: str) -> None:
    """The sweep re-queued the job and another worker claimed it."""
    with factory() as s:
        s.query(PlanGenerationJob).filter(PlanGenerationJob.id == job_id).update(
            {"status": "running", "worker_id": "host-B:2:bbbb", "attempt_count": 7},
            synchronize_session=False,
        )
        s.commit()


async def test_a_displaced_run_whose_progress_write_fails_dispatches_nothing(real_db, monkeypatch):
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo

    seed_job(real_db.factory, "gap1")
    leaf = RecordedLeaf()

    async def broken_progress(self, *, job_id, step):
        raise OperationalError("UPDATE", {}, Exception("server closed the connection unexpectedly"))

    async def script(llm, report):
        _displace(real_db.factory, "gap1")
        await report("author_grounded_rehabilitation_plan")  # swallowed: the stopper is blind
        await llm.call_with_tool(request())
        return good_outcome()

    patch_pipeline(monkeypatch, leaf, script)
    monkeypatch.setattr(SqlJobRepo, "update_progress", broken_progress)
    await worker._run_job(job_id="gap1", payload=dict(PAYLOAD))

    assert leaf.dispatched == [], "a displaced run bought a provider request"
    assert call_rows(real_db.factory, "gap1") == [], "a displaced run reserved a paid call"
    row = job_row(real_db.factory, "gap1")
    assert (row.status, row.worker_id, row.attempt_count) == ("running", "host-B:2:bbbb", 7), (
        "the displaced run wrote over its successor's claim"
    )


async def test_a_lease_lost_mid_call_lets_the_paid_request_land_and_buys_no_other(
    real_db, monkeypatch
):
    seed_job(real_db.factory, "r602")
    hold = asyncio.Event()
    leaf = RecordedLeaf(hold=hold)

    async def script(llm, report):
        await report("author_grounded_rehabilitation_plan")
        await llm.call_with_tool(request("author_grounded_rehabilitation_plan"))
        await llm.call_with_tool(request("verify_complete_artifact"))  # must be refused
        return good_outcome()

    patch_pipeline(monkeypatch, leaf, script)
    monkeypatch.setattr(worker, "HEARTBEAT_INTERVAL_SECONDS", 0.01)

    run = asyncio.create_task(worker._run_job(job_id="r602", payload=dict(PAYLOAD)))
    await asyncio.wait_for(leaf.started.wait(), 10)
    _displace(real_db.factory, "r602")
    await asyncio.sleep(0.5)  # many beats: the loss is seen while the call is held
    hold.set()
    cancelled = False
    try:
        await asyncio.wait_for(run, 20)
    except asyncio.CancelledError:
        cancelled = True

    rows = call_rows(real_db.factory, "r602")
    assert [(r.stage, r.outcome) for r in rows] == [
        ("author_grounded_rehabilitation_plan", "completed")
    ], "the paid request was aborted instead of landing as a replayable receipt"
    assert rows[0].output_tokens == 50 and rows[0].estimated_cost_usd is not None
    assert not cancelled
    assert leaf.dispatched == ["author_grounded_rehabilitation_plan"], (
        "a run that lost its lease bought another request"
    )
    row = job_row(real_db.factory, "r602")
    assert (row.status, row.worker_id, row.attempt_count) == ("running", "host-B:2:bbbb", 7)


async def test_a_lost_lease_with_nothing_on_the_wire_still_stops_at_once(real_db, monkeypatch):
    """The displacement stop itself is unchanged when no request is in flight."""
    seed_job(real_db.factory, "idle")
    leaf = RecordedLeaf()
    spun: list[int] = []

    async def script(llm, report):
        await report("author_grounded_rehabilitation_plan")
        _displace(real_db.factory, "idle")
        for index in range(500):  # local work, no stage boundary, no request
            spun.append(index)
            await asyncio.sleep(0.01)
        return good_outcome()

    patch_pipeline(monkeypatch, leaf, script)
    monkeypatch.setattr(worker, "HEARTBEAT_INTERVAL_SECONDS", 0.01)
    try:
        await worker._run_job(job_id="idle", payload=dict(PAYLOAD))
    except asyncio.CancelledError:
        pass
    assert len(spun) < 500, "the displaced run was not stopped"
    assert leaf.dispatched == []
