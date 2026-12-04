"""A finished generation is never re-queued while it writes its result (ledger OM-9, C6-9).

The heartbeat stopped the moment the paid work ended. Everything after it -- the
evidence-ledger write, serialising the result, the fenced terminal write, each
waiting out a database outage for up to a minute -- ran with no beat, so
bookkeeping longer than the staleness window let the orphan sweep re-queue a
job whose plan was already paid for, and run it again.

Driven through the real worker, SqlJobRepo and recover_orphaned_jobs over
SQLite; the staleness window is shrunk so the sweep runs inside the test.
"""

from __future__ import annotations

import time

from app.features.plan_generation.jobs import recovery, worker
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


async def test_slow_bookkeeping_keeps_the_lease_and_the_sweep_leaves_the_job_alone(
    real_db, monkeypatch
):
    seed_job(real_db.factory, "slow-books")
    leaf = RecordedLeaf()
    swept: list = []

    async def script(llm, report):
        await report("author_grounded_rehabilitation_plan")
        await llm.call_with_tool(request())
        return good_outcome()

    real_result = worker._outcome_to_result

    def slow_result(outcome, **kw):
        # Bookkeeping that outlasts the staleness window, then another
        # process's orphan sweep runs.
        time.sleep(0.6)
        with real_db.factory() as session:
            swept.append(
                recovery.recover_orphaned_jobs(
                    session, schedule=lambda job_id, payload: None, statuses=("running",)
                )
            )
        return real_result(outcome, **kw)

    patch_pipeline(monkeypatch, leaf, script)
    monkeypatch.setattr(worker, "HEARTBEAT_INTERVAL_SECONDS", 0.02)
    monkeypatch.setattr(recovery, "HEARTBEAT_STALE_SECONDS", 0.3)
    monkeypatch.setattr(worker, "_outcome_to_result", slow_result)

    await worker._run_job(job_id="slow-books", payload=dict(PAYLOAD))

    assert swept and swept[0].resumed == [], "the sweep re-queued a finished, paid job"
    assert "slow-books" in swept[0].left_alive
    row = job_row(real_db.factory, "slow-books")
    assert row.status == "succeeded", "the finished plan was discarded"
    assert leaf.dispatched == ["author_grounded_rehabilitation_plan"]
    assert [c.outcome for c in call_rows(real_db.factory, "slow-books")] == ["completed"]
