"""A queued job that can only become a draft is claimed now, not left to expire.

Past its last useful resume (deadline - 20 s) no stage can be funded: claimed,
the job is delivered as the JOB_LIMIT doctor draft without a paid call
(NEVER-FAIL). Held behind a full process or its clinic's share, it can only
expire as `failed` (preview 2026-10-07, job 4afc5a81).
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.features.plan_generation.jobs import worker
from app.models.plan_generation_job import PlanGenerationJob


def _seed(factory, job_id, *, clinic, seconds_left, created_ago=1):
    now = datetime.now(timezone.utc)
    with factory() as db:
        db.add(PlanGenerationJob(id=job_id, doctor_id=7, clinic_id=clinic, request_payload={},
                                 request_hash=f"hash-{job_id}", status="queued",
                                 created_at=now - timedelta(seconds=created_ago),
                                 generation_deadline_at=now + timedelta(seconds=seconds_left)))
        db.commit()


def test_the_poll_offers_a_draft_only_job_first(factory, monkeypatch):
    monkeypatch.setattr(worker, "SessionLocal", factory)
    _seed(factory, "fresh", clinic=11, seconds_left=230)
    _seed(factory, "near-deadline", clinic=11, seconds_left=10, created_ago=230)
    polled = worker._queued_jobs()
    assert [tuple(row) for row in polled][:1] == [("near-deadline", 11)]
    assert [getattr(row, "draft_only", False) for row in polled] == [True, False]


@pytest.mark.asyncio
async def test_a_draft_only_job_is_started_past_a_full_process(monkeypatch):
    started: list[str] = []
    release = asyncio.Event()

    async def poll(fn, *args, **kwargs):
        del fn, args, kwargs
        return [worker.QueuedJob("near-deadline", 2, True), worker.QueuedJob("running-one", 1),
                worker.QueuedJob("waits-for-a-slot", 1)]

    async def run_job(*, job_id, payload=None):
        del payload
        started.append(job_id)
        await release.wait()

    monkeypatch.setattr(worker, "db_in_thread", poll)
    monkeypatch.setattr(worker, "_run_job", run_job)
    monkeypatch.setattr(worker, "_DISPATCH_WAKE", asyncio.Event())
    monkeypatch.setattr(worker, "_max_inflight", lambda: 1)
    monkeypatch.setattr(worker, "_max_inflight_per_clinic", lambda: 1)
    monkeypatch.setattr(worker, "_claim_policy", lambda: object())
    monkeypatch.setattr(worker, "_real_api_gate_allows_claims", lambda: True)
    for registry in (worker._DISPATCHED_IDS, worker._INFLIGHT_BY_CLINIC, worker._CRASHED_UNTIL):
        registry.clear()
    task = asyncio.create_task(worker._dispatcher_loop())
    await asyncio.sleep(0.3)
    release.set()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    # The draft-only job does not take the process's one slot from a paid run.
    assert sorted(started) == ["near-deadline", "running-one"]


@pytest.mark.asyncio
async def test_a_closed_paid_gate_still_lets_a_draft_only_job_become_its_draft(monkeypatch):
    """NEVER-FAIL e8 holds the queue while no paid request may go out; a job
    that can only be a draft makes none, so it is claimed and delivered, not
    left to expire (preview 2026-10-07: three jobs enqueued, never claimed,
    expired at their 240 s deadline). A job that would buy calls stays held."""
    started: list[str] = []
    release = asyncio.Event()

    async def poll(fn, *args, **kwargs):
        del fn, args, kwargs
        return [worker.QueuedJob("held-paid-job", 1), worker.QueuedJob("near-deadline", 2, True)]

    async def run_job(*, job_id, payload=None):
        del payload
        started.append(job_id)
        await release.wait()

    monkeypatch.setattr(worker, "db_in_thread", poll)
    monkeypatch.setattr(worker, "_run_job", run_job)
    monkeypatch.setattr(worker, "_DISPATCH_WAKE", asyncio.Event())
    monkeypatch.setattr(worker, "_max_inflight", lambda: 6)
    monkeypatch.setattr(worker, "_claim_policy", lambda: object())
    monkeypatch.setattr(worker, "_real_api_gate_allows_claims", lambda: False)
    for registry in (worker._DISPATCHED_IDS, worker._INFLIGHT_BY_CLINIC, worker._CRASHED_UNTIL, worker._DRAFT_ONLY_IDS):
        registry.clear()
    task = asyncio.create_task(worker._dispatcher_loop())
    await asyncio.sleep(0.3)
    release.set()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert started == ["near-deadline"]
