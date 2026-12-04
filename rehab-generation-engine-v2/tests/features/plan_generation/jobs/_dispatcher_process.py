"""Process B of tests/features/plan_generation/jobs/test_a_job_queued_elsewhere_is_claimed_at_once.py.

Runs this process's real job dispatcher (worker.start_job_dispatcher: queue poll, idle
wait, cross-process wake) against DATABASE_URL / APP_DATABASE_URL. Only the generation
itself is replaced: a claimed job prints `CLAIMED <id> <unix time> by_poll=<bool>` and
holds its slot. `O47_WAKE_LISTENER=off` points the listener at a closed port, so the
idle-poll fallback is what claims.
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
import time

logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(name)s %(message)s")

from app.features.plan_generation.jobs import queue_wake, worker  # noqa: E402


async def _claimed(*, job_id: str, payload=None) -> None:
    print(f"CLAIMED {job_id} {time.time():.6f} by_poll={worker._WOKEN_BY_POLL}", flush=True)
    await asyncio.sleep(3600)


worker._run_job = _claimed
worker._policy_allows_claims = lambda: True
if os.environ.get("O47_WAKE_LISTENER") == "off":
    queue_wake._dsn = lambda: "postgresql://nobody:x@127.0.0.1:9/none?connect_timeout=1"


async def main() -> None:
    worker.start_job_dispatcher()
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        state = queue_wake.status()
        if state["listening"] or (os.environ.get("O47_WAKE_LISTENER") == "off" and state["last_error"]):
            break
        await asyncio.sleep(0.05)
    # Let the first queue poll finish, so the loop is in its idle wait.
    await asyncio.sleep(1.0)
    print(f"READY listening={queue_wake.status()['listening']}", flush=True)
    await asyncio.sleep(float(os.environ.get("O47_CHILD_SECONDS", "25")))
    await worker.stop_job_dispatcher()


asyncio.run(main())
