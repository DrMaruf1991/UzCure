"""The dispatcher never stacks connections and the loop never closes a session (UA-2, UA-4).

UA-2: the queue poll was abandoned after 15 s, but its executor thread kept its
pooled connection until the database answered, and the next tick started
another. Under a hung database every tick took one more connection.

UA-4: `Session.close()` (a pool return and a rollback round trip) ran on the
event loop in the heartbeat, the unreadable-job path and the end of every run,
stalling every request and generation in the process behind it.
"""

from __future__ import annotations

import asyncio
import threading

from sqlalchemy.orm import Session, sessionmaker

from app.features.plan_generation.jobs import worker
from tests.features.plan_generation.jobs.real_worker_harness import (  # noqa: F401
    PAYLOAD,
    RecordedLeaf,
    good_outcome,
    patch_pipeline,
    real_db,
    request,
    seed_job,
)


async def test_a_hung_queue_poll_is_never_doubled(monkeypatch):
    release = threading.Event()
    lock = threading.Lock()
    state = {"inside": 0, "most": 0, "calls": 0}

    def hung_poll():
        with lock:
            state["inside"] += 1
            state["calls"] += 1
            state["most"] = max(state["most"], state["inside"])
        release.wait(10)
        with lock:
            state["inside"] -= 1
        return []

    real_wait_for = asyncio.wait_for

    async def short_wait_for(aw, timeout):
        # The poll's 15 s bound, shrunk for the test; every other wait unchanged.
        return await real_wait_for(aw, 0.05 if timeout == 15.0 else timeout)

    monkeypatch.setattr(worker, "_queued_jobs", hung_poll)
    monkeypatch.setattr(worker, "_IDLE_POLL_SECONDS", 0.01)
    monkeypatch.setattr(asyncio, "wait_for", short_wait_for)
    loop_task = asyncio.create_task(worker._dispatcher_loop())
    try:
        await asyncio.sleep(0.6)  # a dozen poll timeouts
        assert state["most"] == 1 and state["calls"] == 1, (
            f"{state['most']} polls held connections at once ({state['calls']} started)"
        )
    finally:
        loop_task.cancel()
        await asyncio.gather(loop_task, return_exceptions=True)
        release.set()


async def test_no_worker_session_is_closed_on_the_event_loop(real_db, monkeypatch):
    loop_thread = threading.get_ident()
    closed_on: list[int] = []

    class RecordingSession(Session):
        def close(self):
            closed_on.append(threading.get_ident())
            super().close()

    factory = sessionmaker(bind=real_db.engine, expire_on_commit=False, class_=RecordingSession)
    seed_job(real_db.factory, "close-off-loop")

    async def script(llm, report):
        await report("author_grounded_rehabilitation_plan")
        await asyncio.sleep(0.1)  # several heartbeats
        await llm.call_with_tool(request())
        return good_outcome()

    patch_pipeline(monkeypatch, RecordedLeaf(), script)
    monkeypatch.setattr(worker, "SessionLocal", factory)
    monkeypatch.setattr(worker, "HEARTBEAT_INTERVAL_SECONDS", 0.01)
    await worker._run_job(job_id="close-off-loop", payload=dict(PAYLOAD))

    assert len(closed_on) >= 3, "the run, its payload read and its beats closed sessions"
    assert loop_thread not in closed_on, (
        f"{closed_on.count(loop_thread)} session close(s) ran on the event loop"
    )
