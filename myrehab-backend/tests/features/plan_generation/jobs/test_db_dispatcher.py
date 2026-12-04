import asyncio

import pytest

from app.features.plan_generation.jobs import worker


@pytest.mark.asyncio
async def test_dispatcher_polls_ids_and_deduplicates_local_launches(monkeypatch):
    started = asyncio.Event()
    release = asyncio.Event()
    calls = []

    async def fake_db_in_thread(fn, *args, **kwargs):
        del fn, args, kwargs
        # (job_id, clinic_id): the poll carries the tenant from the durable row
        # so the dispatcher can bound one clinic's share of the process; the
        # payload is read later, by the one job that starts.
        return [("durable-job", 4242)]

    async def fake_run_job(*, job_id, payload=None):
        calls.append((job_id, payload))
        started.set()
        await release.wait()

    monkeypatch.setattr(worker, "db_in_thread", fake_db_in_thread)
    monkeypatch.setattr(worker, "_run_job", fake_run_job)
    monkeypatch.setattr(worker, "_DISPATCH_WAKE", asyncio.Event())
    worker._DISPATCHED_IDS.clear()
    worker._INFLIGHT_BY_CLINIC.clear()
    task = asyncio.create_task(worker._dispatcher_loop())
    await asyncio.wait_for(started.wait(), timeout=1)
    await asyncio.sleep(0.02)
    assert calls == [("durable-job", None)]
    release.set()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_schedule_only_wakes_database_dispatcher(monkeypatch):
    calls = []

    class Wake:
        def set(self):
            calls.append("wake")

    monkeypatch.setattr(worker, "start_job_dispatcher", lambda: calls.append("start"))
    monkeypatch.setattr(worker, "_DISPATCH_WAKE", Wake())
    worker.schedule_job("job", {"untrusted": "caller copy"})
    assert calls == ["start", "wake"]
