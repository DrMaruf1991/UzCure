"""A graceful stop lets running generations FINISH before anything is cancelled (RC-1).

Before the fix `app/main.py` cancelled every in-flight generation at once, and
the stop budgets (gunicorn --graceful-timeout 30, Docker stop_grace_period 40 s)
were shorter than one provider call (17-80 s). The cancelled call's answer was
lost for good (store=False), the job failed CANDIDATE_DISPATCH_UNRESOLVED and
the doctor's next Generate bought every completed call again.

The real-process proof (SIGTERM to a live server mid-author, the job completes
with three calls and no repurchase) is the release gate
tests/gates/test_failure_injection_gate.py::test_a_dur_7_*.
"""

from __future__ import annotations

import asyncio
import inspect
import re
import time
from pathlib import Path

import pytest

from app.features.plan_generation.jobs import worker

REPO = Path(__file__).resolve().parents[4]


@pytest.fixture
def inflight(monkeypatch):
    monkeypatch.setattr(worker, "_INFLIGHT_TASKS", set())
    monkeypatch.setattr(worker, "_TASK_BY_JOB", {})
    monkeypatch.setattr(worker, "_GENERATION_DEADLINE_BY_JOB", {})

    def start(job_id: str, coro, *, deadline_in: float | None):
        task = asyncio.get_running_loop().create_task(coro)
        worker._INFLIGHT_TASKS.add(task)
        worker._TASK_BY_JOB[job_id] = task
        if deadline_in is not None:
            worker._GENERATION_DEADLINE_BY_JOB[job_id] = time.monotonic() + deadline_in
        return task

    return start


@pytest.mark.asyncio
async def test_a_generation_inside_its_deadline_is_waited_for_not_cancelled(inflight):
    finished = asyncio.Event()

    async def generation():
        await asyncio.sleep(0.3)  # the provider answers after the signal
        finished.set()

    task = inflight("job-a", generation(), deadline_in=60.0)
    result = await worker.drain_inflight_jobs()
    assert result == {"drained": 1, "cancelled": 0}
    assert finished.is_set() and not task.cancelled()


@pytest.mark.asyncio
async def test_a_run_past_its_deadline_and_tail_is_cancelled(inflight):
    async def runaway():
        await asyncio.sleep(3600)

    task = inflight("job-b", runaway(), deadline_in=-(worker.DRAIN_FINALIZATION_SECONDS + 1))
    result = await worker.drain_inflight_jobs()
    assert result == {"drained": 0, "cancelled": 1}
    assert task.cancelled()


@pytest.mark.asyncio
async def test_the_drain_never_waits_beyond_its_ceiling(inflight):
    async def slow():
        await asyncio.sleep(3600)

    task = inflight("job-c", slow(), deadline_in=None)  # just claimed: full deadline
    started = time.monotonic()
    result = await worker.drain_inflight_jobs(ceiling_s=0.2)
    assert time.monotonic() - started < 5
    assert result == {"drained": 0, "cancelled": 1} and task.cancelled()


@pytest.mark.asyncio
async def test_nothing_in_flight_returns_at_once(inflight):
    assert await worker.drain_inflight_jobs() == {"drained": 0, "cancelled": 0}


def test_the_drain_ceiling_covers_the_whole_generation_deadline():
    from app.features.plan_generation.application.dispatch_budget import (
        GENERATION_DEADLINE_SECONDS,
    )

    assert worker.shutdown_drain_ceiling_seconds() >= GENERATION_DEADLINE_SECONDS


def test_shutdown_drains_before_it_cancels_releases_or_disposes():
    import app.main as main_mod

    src = inspect.getsource(main_mod.lifespan)
    drain_at = src.index("await drain_inflight_jobs()")
    assert drain_at < src.index("release_jobs_for_shutdown(_rel_db")
    assert drain_at < src.index("db_engine.dispose()")
    assert drain_at < src.index("_task.cancel()")
    # The sequence's own cap is sized from the drain, not a fixed 30 s.
    assert "timeout=_shutdown_budget" in src
    assert "shutdown_drain_ceiling_seconds() + 30.0" in src


def test_the_server_and_container_stop_budgets_outlast_the_drain():
    # The host carries these values (host >= 96ee5074, RC-027): start.sh's
    # GRACEFUL_TIMEOUT_S feeds gunicorn --graceful-timeout, and the api's
    # stop_grace_period is an anchored node (resolved here as Compose resolves it).
    import yaml

    start = (REPO / "start.sh").read_text(encoding="utf-8")
    assert re.search(r'--graceful-timeout "\$GRACEFUL_TIMEOUT_S"', start), "gunicorn must use GRACEFUL_TIMEOUT_S"
    graceful = int(re.search(r"^GRACEFUL_TIMEOUT_S=(\d+)\b", start, re.M).group(1))
    assert graceful >= worker.shutdown_drain_ceiling_seconds() + 30
    compose = yaml.safe_load((REPO / "deploy" / "hetzner" / "compose" / "app.yml").read_text(encoding="utf-8"))
    raw = str(compose["services"]["api"]["stop_grace_period"])
    parts = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", raw)
    assert parts and any(parts.groups()), raw
    grace = int(parts.group(1) or 0) * 3600 + int(parts.group(2) or 0) * 60 + int(parts.group(3) or 0)
    assert grace > graceful