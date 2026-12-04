"""Scheduler run-ledger observability.

The in-process APScheduler previously left no durable trace of a run — a job that
died or misfired was invisible outside ephemeral logs. These tests cover the
ledger the event listener now writes: execution / error / miss rows, and the
retention prune that keeps it bounded.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_EXECUTED, EVENT_JOB_MISSED

from app.db.database import SessionLocal
from app.models.scheduler_job_run import SchedulerJobRun
from app.services import background_scheduler as bs


def _count(status=None, job_id=None):
    db = SessionLocal()
    try:
        q = db.query(SchedulerJobRun)
        if status:
            q = q.filter(SchedulerJobRun.status == status)
        if job_id:
            q = q.filter(SchedulerJobRun.job_id == job_id)
        return q.count()
    finally:
        db.close()


def test_executed_event_records_a_run():
    before = _count(job_id="unit_exec")
    ev = SimpleNamespace(
        code=EVENT_JOB_EXECUTED,
        job_id="unit_exec",
        scheduled_run_time=datetime.now(timezone.utc),
        exception=None,
    )
    bs._on_job_event(ev)
    assert _count(job_id="unit_exec") == before + 1
    assert _count(status="executed", job_id="unit_exec") >= 1


def test_error_event_records_status_and_message():
    ev = SimpleNamespace(
        code=EVENT_JOB_ERROR,
        job_id="unit_err",
        scheduled_run_time=datetime.now(timezone.utc),
        exception=ValueError("boom"),
    )
    bs._on_job_event(ev)
    db = SessionLocal()
    try:
        row = (
            db.query(SchedulerJobRun)
            .filter(SchedulerJobRun.job_id == "unit_err", SchedulerJobRun.status == "error")
            .order_by(SchedulerJobRun.id.desc())
            .first()
        )
        assert row is not None
        assert "boom" in (row.error or "")
    finally:
        db.close()


def test_missed_event_records_miss():
    ev = SimpleNamespace(
        code=EVENT_JOB_MISSED,
        job_id="unit_miss",
        scheduled_run_time=datetime.now(timezone.utc),
    )
    bs._on_job_event(ev)
    assert _count(status="missed", job_id="unit_miss") >= 1


def test_submit_then_execute_records_duration():
    sched_time = datetime.now(timezone.utc)
    bs._on_job_submitted(
        SimpleNamespace(job_id="unit_dur", scheduled_run_times=[sched_time])
    )
    bs._on_job_event(
        SimpleNamespace(
            code=EVENT_JOB_EXECUTED, job_id="unit_dur", scheduled_run_time=sched_time, exception=None
        )
    )
    db = SessionLocal()
    try:
        row = (
            db.query(SchedulerJobRun)
            .filter(SchedulerJobRun.job_id == "unit_dur")
            .order_by(SchedulerJobRun.id.desc())
            .first()
        )
        assert row is not None
        assert row.duration_ms is not None and row.duration_ms >= 0
    finally:
        db.close()


async def test_retention_prunes_old_rows():
    db = SessionLocal()
    try:
        old = SchedulerJobRun(
            job_id="unit_old",
            status="executed",
            recorded_at=datetime.now(timezone.utc) - timedelta(days=30),
        )
        db.add(old)
        db.commit()
        assert _count(job_id="unit_old") == 1
    finally:
        db.close()

    await bs.scheduler_run_retention_job()
    assert _count(job_id="unit_old") == 0
