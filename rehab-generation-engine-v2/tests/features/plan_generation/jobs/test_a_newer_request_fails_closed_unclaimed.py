"""A request from a newer build fails closed on an older worker, without a claim
(ledger OM-13, owner decision HX CS-6).

The command forbids unknown fields and was validated only after `mark_running`.
A request enqueued by a newer build therefore consumed a claim and ended
UNEXPECTED_ERROR (not retryable), and each Retry burned another claim the same
way. Driven through the real worker and SqlJobRepo over SQLite.
"""

from __future__ import annotations

from app.features.plan_generation.jobs import worker
from tests.features.plan_generation.jobs.real_worker_harness import (  # noqa: F401
    PAYLOAD,
    RecordedLeaf,
    call_rows,
    good_outcome,
    job_row,
    patch_pipeline,
    real_db,
    seed_job,
)


async def test_a_newer_builds_request_is_refused_before_the_claim(real_db, monkeypatch):
    seed_job(real_db.factory, "newer")
    leaf = RecordedLeaf()
    ran: list[int] = []

    async def script(llm, report):
        ran.append(1)
        return good_outcome()

    patch_pipeline(monkeypatch, leaf, script)
    newer = {**PAYLOAD, "field_added_by_a_newer_build": "value"}
    await worker._run_job(job_id="newer", payload=newer)

    row = job_row(real_db.factory, "newer")
    # NEVER-FAIL e10: not failed. It waits queued and UNCLAIMED, so the newer
    # build's worker claims it after the backoff; the operator is alerted.
    from app.features.plan_generation.jobs.ai_service_wait import WAIT_STEP

    assert (row.status, row.progress_step) == ("queued", WAIT_STEP), (row.status, row.error_code)
    assert row.worker_id is None and row.error_code is None
    assert (row.attempt_count or 0) == 0, "the refusal consumed a claim"
    assert "value" not in (row.error_detail or ""), "a request value reached the row"
    assert ran == [] and leaf.dispatched == [] and call_rows(real_db.factory, "newer") == []


async def test_a_request_this_build_can_read_still_runs(real_db, monkeypatch):
    seed_job(real_db.factory, "current")

    async def script(llm, report):
        await report("author_grounded_rehabilitation_plan")
        return good_outcome()

    patch_pipeline(monkeypatch, RecordedLeaf(), script)
    await worker._run_job(job_id="current", payload=dict(PAYLOAD))
    assert job_row(real_db.factory, "current").status == "succeeded"
