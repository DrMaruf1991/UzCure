"""The per-clinic share bounds a clinic only while ANOTHER clinic's job waits.

Measured on preview, 2026-10-07 11:05:41: four doctors of one clinic submitted
together; one process took three (its per-clinic share), and the fourth, job
4afc5a81, sat queued 153.4 s while that process had three free slots, until
its immutable 240 s deadline could no longer fund the first stage and it
expired. The share was not work-conserving: it held a job back from a free
slot that no other clinic wanted.
"""
from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.jobs import worker

PROCESS_SLOTS = 6
CLINIC_SHARE = 3


async def _one_pass(monkeypatch, queued):
    started: list[str] = []
    release = asyncio.Event()

    async def poll(fn, *args, **kwargs):
        del fn, args, kwargs
        return list(queued)

    async def run_job(*, job_id, payload=None):
        del payload
        started.append(job_id)
        await release.wait()

    monkeypatch.setattr(worker, "db_in_thread", poll)
    monkeypatch.setattr(worker, "_run_job", run_job)
    monkeypatch.setattr(worker, "_DISPATCH_WAKE", asyncio.Event())
    monkeypatch.setattr(worker, "_max_inflight", lambda: PROCESS_SLOTS)
    monkeypatch.setattr(worker, "_max_inflight_per_clinic", lambda: CLINIC_SHARE)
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
    await asyncio.sleep(0)
    return started


@pytest.mark.asyncio
async def test_one_clinics_fourth_job_takes_a_free_slot(monkeypatch):
    queued = [(f"clinic-1-job-{i}", 1) for i in range(4)]
    started = await _one_pass(monkeypatch, queued)
    assert sorted(started) == sorted(job for job, _ in queued)


@pytest.mark.asyncio
async def test_the_share_still_yields_to_another_clinic_that_waits(monkeypatch):
    # Round-robin poll order (worker._queued_jobs): each clinic's oldest first.
    queued = [("a-0", 1), ("b-0", 2), ("a-1", 1), ("a-2", 1), ("a-3", 1),
              ("b-1", 2), ("b-2", 2), ("b-3", 2)]
    started = await _one_pass(monkeypatch, queued)
    by_clinic = {1: [j for j in started if j.startswith("a")], 2: [j for j in started if j.startswith("b")]}
    assert len(started) == PROCESS_SLOTS
    assert len(by_clinic[1]) == CLINIC_SHARE and len(by_clinic[2]) == CLINIC_SHARE


@pytest.mark.asyncio
async def test_two_clinics_over_their_share_never_idle_a_slot_between_them(monkeypatch):
    """Each clinic over its share, both waiting: deferring each to the other
    would leave the free slots idle. A clinic defers only to one that can use
    the slot (under its own share)."""
    worker._INFLIGHT_BY_CLINIC.clear()
    monkeypatch.setattr(worker, "_max_inflight_per_clinic", lambda: CLINIC_SHARE)
    monkeypatch.setattr(worker, "_max_inflight", lambda: PROCESS_SLOTS * 2)
    worker._INFLIGHT_TASKS.clear()
    worker._INFLIGHT_BY_CLINIC.update({1: CLINIC_SHARE, 2: CLINIC_SHARE})
    try:
        assert not worker._clinic_share_defers(1, {1: 2, 2: 2})
        assert worker._clinic_share_defers(1, {1: 2, 3: 1})
    finally:
        worker._INFLIGHT_BY_CLINIC.clear()
