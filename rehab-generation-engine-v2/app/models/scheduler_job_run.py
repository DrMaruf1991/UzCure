"""Scheduler job-run ledger — durable observability for the in-process
APScheduler.

The background scheduler runs ~45 jobs (task generation, medication / exercise
reminders, missed-dose sweeps, evidence maintenance, audit-chain verification).
Before this ledger the only trace a job left was an unstructured log line, and a
job that silently died, hung, or misfired produced no durable signal — an
operator could not answer "did medication_reminder fire in the last 5 minutes?"
or "did last night's daily_task_generation succeed, and how long did it take?".

Each APScheduler execution/error/miss writes one row here via a scheduler event
listener, so recent job health is queryable (GET /api/scheduler/runs). This is
a global ops table — no tenant/PHI data, so it is not clinic-scoped.
"""

from sqlalchemy import Column, DateTime, Integer, String, Text
from sqlalchemy.sql import func

from app.db.database import Base


class SchedulerJobRun(Base):
    __tablename__ = "scheduler_job_runs"

    id = Column(Integer, primary_key=True, index=True)
    job_id = Column(String(120), nullable=False, index=True)
    job_name = Column(String(200), nullable=True)
    # 'executed' (ran to completion), 'error' (raised into the scheduler),
    # 'missed' (misfire — the run window elapsed before it could start), or
    # 'skipped' (the previous run was still going when this one fired).
    status = Column(String(16), nullable=False, index=True)
    scheduled_run_time = Column(DateTime(timezone=True), nullable=True)
    recorded_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    duration_ms = Column(Integer, nullable=True)
    # Exception text for status='error' (truncated); NULL otherwise.
    error = Column(Text, nullable=True)
