"""A cancelled run says who cancelled it, and the recovery docs name the caller
that exists (ledger C6-6, C6-7, C-C2 Gap3).

Every cancel was logged `plan_v2_job_cancelled_for_shutdown`, so a doctor's
cancel and a lost claim read as deploys. The recovery docstrings described a
startup orphan sweep the host no longer runs.
"""

from __future__ import annotations

import asyncio
import inspect
import logging

from app.features.plan_generation.jobs import recovery, worker
from tests.features.plan_generation.jobs.real_worker_harness import (  # noqa: F401
    PAYLOAD,
    RecordedLeaf,
    good_outcome,
    patch_pipeline,
    real_db,
    seed_job,
)


async def test_a_doctors_cancel_is_not_logged_as_a_shutdown(real_db, monkeypatch, caplog):
    seed_job(real_db.factory, "doctor-cancel")
    started = asyncio.Event()

    async def script(llm, report):
        await report("author_grounded_rehabilitation_plan")
        started.set()
        await asyncio.sleep(30)
        return good_outcome()

    patch_pipeline(monkeypatch, RecordedLeaf(), script)
    caplog.set_level(logging.WARNING, logger=worker.logger.name)
    run = asyncio.create_task(worker._run_job(job_id="doctor-cancel", payload=dict(PAYLOAD)))
    worker._TASK_BY_JOB["doctor-cancel"] = run
    try:
        await asyncio.wait_for(started.wait(), 10)
        assert worker.cancel_inflight_job("doctor-cancel") is True
        await asyncio.gather(run, return_exceptions=True)
    finally:
        worker._TASK_BY_JOB.pop("doctor-cancel", None)

    text = caplog.text
    assert "for_shutdown" not in text, "a doctor's cancel was logged as a shutdown"
    assert "plan_v2_job_cancelled job_id=doctor-cancel reason=cancelled_by_request" in text
    assert "doctor-cancel" not in worker._CANCEL_REASON


def test_the_recovery_docs_name_no_startup_sweep():
    for doc in (
        recovery.__doc__,
        recovery.recover_orphaned_jobs.__doc__,
        worker._sweep_stuck_jobs.__doc__,
    ):
        assert "called at startup" not in doc
        assert "same function startup calls" not in doc
        assert "Both the boot call" not in doc
    assert "_sweep_stuck_jobs" in inspect.getsource(recovery)
