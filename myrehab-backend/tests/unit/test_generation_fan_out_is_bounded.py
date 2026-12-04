"""A burst of queued generations must not become unbounded concurrency.

`_dispatcher_loop` created an asyncio task for EVERY queued row it saw -- up to
20 per ~1s poll -- with no ceiling and no semaphore. `inflight_job_count()`
already existed and was consulted only at shutdown.

Nothing downstream absorbs that. The DB pool, the provider rate limits and the
CPU are all finite, so an overload did not degrade gracefully: it surfaced as
correlated failure of every in-flight clinical generation at once, including
ones that had nearly finished and cost real money. One clinic's Monday morning
could take out another clinic's.

Excess work now stays `queued` in Postgres -- the ledger -- and is claimed as
capacity frees. A doctor waits a little longer instead of everyone's generation
dying together.
"""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.jobs import worker


@pytest.fixture(autouse=True)
def _clean():
    worker._INFLIGHT_TASKS.clear()
    worker._DISPATCHED_IDS.clear()
    worker._TASK_BY_JOB.clear()
    yield
    worker._INFLIGHT_TASKS.clear()
    worker._DISPATCHED_IDS.clear()
    worker._TASK_BY_JOB.clear()


def _dispatch_one_poll(queued_ids, limit, monkeypatch, clinics=None):
    """Run exactly one pass of the dispatcher against a fixed queue."""
    started: list[str] = []

    async def _never_finishes(*, job_id, payload=None):
        started.append(job_id)
        await asyncio.Event().wait()

    monkeypatch.setattr(worker, "_max_inflight", lambda: limit)
    monkeypatch.setattr(worker, "_run_job", _never_finishes)

    async def _main():
        async def _fake_queued():
            # (job_id, clinic_id): the dispatcher needs the tenant to apply a
            # per-clinic admission quota; the payload is read by the job itself.
            tenants = clinics or [1] * len(queued_ids)
            return [(j, tenants[i]) for i, j in enumerate(queued_ids)]

        async def _fake_db_in_thread(fn):
            return await _fake_queued()

        monkeypatch.setattr(worker, "db_in_thread", _fake_db_in_thread)
        task = asyncio.create_task(worker._dispatcher_loop())
        await asyncio.sleep(0.15)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        for t in list(worker._INFLIGHT_TASKS):
            t.cancel()
        await asyncio.sleep(0)

    asyncio.run(_main())
    return started


def test_a_burst_of_twenty_from_many_clinics_stops_at_the_global_limit(monkeypatch):
    """The process-wide ceiling: an unbounded burst fails every in-flight job."""
    ids = [f"job{i}" for i in range(20)]
    started = _dispatch_one_poll(
        ids, limit=6, monkeypatch=monkeypatch, clinics=[i + 1 for i in range(20)]
    )
    assert len(started) == 6, (
        f"dispatched {len(started)} concurrent generations against a limit of 6; "
        "an unbounded burst is what fails every in-flight job together"
    )


def test_a_burst_of_twenty_from_ONE_clinic_stops_far_earlier(monkeypatch):
    """The per-tenant quota, which binds before the global ceiling does.

    Twenty jobs from one clinic used to fill the whole dispatch window, so every
    other clinic waited behind a single tenant's queue. The global limit alone
    cannot fix that: it bounds the total and says nothing about whose work it
    is.
    """
    ids = [f"job{i}" for i in range(20)]
    started = _dispatch_one_poll(ids, limit=6, monkeypatch=monkeypatch)
    assert 0 < len(started) < 6, (
        f"one clinic took {len(started)} of a 6-slot window; the per-tenant "
        "quota is what leaves room for everyone else"
    )


def test_work_over_the_limit_is_deferred_not_dropped(monkeypatch):
    """The deferred jobs must still be queued -- backpressure, not loss."""
    ids = [f"job{i}" for i in range(20)]
    started = _dispatch_one_poll(
        ids, limit=6, monkeypatch=monkeypatch, clinics=[i + 1 for i in range(20)]
    )
    assert set(started).issubset(set(ids))
    # Nothing beyond the limit was marked dispatched, so the next poll is free
    # to claim them once capacity frees.
    assert len(worker._DISPATCHED_IDS) <= 6


def test_a_small_queue_is_unaffected(monkeypatch):
    """The bound must not slow down the normal case."""
    started = _dispatch_one_poll(["a", "b"], limit=6, monkeypatch=monkeypatch)
    assert sorted(started) == ["a", "b"]


def test_the_limit_is_configurable_and_never_zero():
    """A misconfigured ceiling must not wedge every generation forever."""
    from app.core.config import Settings

    field = Settings.model_fields["PLAN_GENERATION_MAX_INFLIGHT"]
    assert field.default >= 1
    assert worker._max_inflight() >= 1
