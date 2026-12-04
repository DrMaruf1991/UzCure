"""SMS worker liveness: watchdog, progress tracking, and stuck-job detection.

Regression cover for the 2026-07-23 incident: the worker logged its startup
lines and then silently stopped draining the queue for ~15 minutes. It never
crashed and never errored, so nothing detected it — real OTPs sat "queued"
while /auth/register kept returning 200. These tests pin the three signals that
now make such a wedge visible and self-healing.
"""

import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from app.db.database import SessionLocal, engine
from app.models.sms_job import SMSJob
from app.services.sms_async import count_stuck_jobs
from app.workers import sms_worker
from tests.fixture_schema import create_tables


@pytest.fixture(autouse=True)
def _ensure_schema():
    # Only sms_jobs — a full create_all pulls in Postgres-only columns the SQLite
    # test engine cannot compile. See test_sms_worker_claim for the same pattern.
    create_tables(engine, SMSJob)
    yield


@pytest.fixture(autouse=True)
def _reset_progress():
    sms_worker._mark_progress()
    yield


@pytest.fixture(autouse=True)
def _clean_jobs():
    """Isolate rows between tests — the stuck-job assertions are exact counts."""
    def _purge():
        db = SessionLocal()
        try:
            db.query(SMSJob).delete()
            db.commit()
        finally:
            db.close()

    _purge()
    yield
    _purge()


def _set_last_progress(seconds_ago: float) -> None:
    """Drive the watchdog via its REAL state.

    Patching _seconds_since_progress does not reliably take effect inside the
    watchdog thread, so these tests move the actual timestamp the watchdog reads.
    """
    with sms_worker._progress_lock:
        sms_worker._last_progress_at = time.monotonic() - seconds_ago


# ─── progress tracking ───────────────────────────────────────────────────────


def test_mark_progress_resets_the_stall_clock():
    _set_last_progress(42.0)
    assert sms_worker._seconds_since_progress() >= 42.0

    sms_worker._mark_progress()
    assert sms_worker._seconds_since_progress() < 1.0


# ─── watchdog ────────────────────────────────────────────────────────────────


def test_watchdog_aborts_process_when_loop_stalls(monkeypatch):
    """A stalled loop must abort the process so start.sh respawns a healthy one."""
    exits: list[int] = []

    def fake_exit(code):
        exits.append(code)
        # Unwind the watchdog thread: the real os._exit never returns, so without
        # this the stubbed loop would keep firing every check interval.
        raise SystemExit(code)

    monkeypatch.setattr(sms_worker.os, "_exit", fake_exit)
    _set_last_progress(10_000)

    # ALWAYS hand the watchdog a stop event. A thread that outlives the test would
    # later see no progress and call the REAL os._exit (monkeypatch is undone by
    # then), killing the pytest process mid-run with no failure report.
    stop = threading.Event()
    # timeout=1 -> check_interval=1, so the first real check happens after ~1s.
    thread = sms_worker._start_watchdog(1, stop_event=stop)
    try:
        assert thread is not None
        thread.join(timeout=10)
        assert exits == [1], "watchdog should abort with a non-zero status"
    finally:
        stop.set()
        thread.join(timeout=5)


def test_watchdog_does_not_abort_while_loop_is_progressing(monkeypatch):
    exits: list[int] = []
    monkeypatch.setattr(sms_worker.os, "_exit", lambda code: exits.append(code))

    stop_pulse = threading.Event()
    stop_watchdog = threading.Event()

    def keep_progressing():
        while not stop_pulse.is_set():
            sms_worker._mark_progress()
            time.sleep(0.05)

    pulse = threading.Thread(target=keep_progressing, daemon=True)
    pulse.start()
    watchdog = sms_worker._start_watchdog(1, stop_event=stop_watchdog)
    try:
        # Several check intervals pass while the loop keeps reporting progress.
        time.sleep(2.5)
        assert exits == [], "a progressing loop must not be aborted"
    finally:
        # Stop the watchdog BEFORE the pulse, so it never observes a stall.
        stop_watchdog.set()
        if watchdog is not None:
            watchdog.join(timeout=5)
        stop_pulse.set()
        pulse.join(timeout=5)


def test_watchdog_can_be_disabled():
    assert sms_worker._start_watchdog(0) is None


# ─── stuck-job detection (/health signal) ────────────────────────────────────


def _make_job(**overrides) -> int:
    db = SessionLocal()
    try:
        job = SMSJob(
            phone="+998901234567",
            message="Your code is 123456",
            status="queued",
            attempts=0,
            max_attempts=5,
            next_retry_at=datetime.now(timezone.utc),
        )
        for key, value in overrides.items():
            setattr(job, key, value)
        db.add(job)
        db.commit()
        db.refresh(job)
        return int(job.id)
    finally:
        db.close()


def test_stuck_job_counted_when_due_long_ago():
    long_ago = datetime.now(timezone.utc) - timedelta(minutes=45)
    _make_job(next_retry_at=long_ago)

    db = SessionLocal()
    try:
        assert count_stuck_jobs(db, older_than_minutes=10) == 1
    finally:
        db.close()


def test_freshly_queued_job_is_not_stuck():
    _make_job(next_retry_at=datetime.now(timezone.utc))

    db = SessionLocal()
    try:
        # A job due right now is normal: the worker claims it within a poll tick.
        assert count_stuck_jobs(db, older_than_minutes=10) == 0
    finally:
        db.close()


def test_sent_job_is_never_stuck():
    long_ago = datetime.now(timezone.utc) - timedelta(minutes=45)
    _make_job(next_retry_at=long_ago, status="sent")

    db = SessionLocal()
    try:
        assert count_stuck_jobs(db, older_than_minutes=10) == 0
    finally:
        db.close()
