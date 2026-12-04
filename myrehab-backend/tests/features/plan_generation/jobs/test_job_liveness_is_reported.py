"""The system must state a job's condition on every read — not once it is too late.

Every plan-job defect so far was found by *waiting*: a job sat at `running`, the
doctor eventually noticed no plan arrived, and only the container logs said why.
`running` meant both "generating right now" and "abandoned, nothing is touching
it", so the broken state was indistinguishable from the healthy one from outside.

These tests pin the condition being reported instead:

  * every status read carries `liveness` ∈ live | stuck | terminal
  * `/health` carries `plan_jobs.stuck`, so the platform reports the condition
    without anyone needing to look at a specific job

If either regresses, a dead generation becomes invisible again.
"""

from __future__ import annotations

import inspect
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.database import Base
from app.features.plan_generation.infrastructure.job_repo import _to_record
from app.features.plan_generation.jobs.identity import HEARTBEAT_STALE_SECONDS
from app.features.plan_generation.jobs.recovery import count_stuck_jobs
from app.models.plan_generation_job import PlanGenerationJob


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine, tables=[PlanGenerationJob.__table__])
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def _row(job_id: str, status: str, **kw) -> PlanGenerationJob:
    return PlanGenerationJob(
        id=job_id,
        doctor_id=1,
        clinic_id=1,
        status=status,
        request_payload={},
        request_hash=f"h_{job_id}",
        created_at=datetime.now(timezone.utc),
        **kw,
    )


def test_running_job_with_a_fresh_beat_reports_live():
    record = _to_record(
        _row("a", "running", worker_id="w1", heartbeat_at=datetime.now(timezone.utc))
    )
    assert record.liveness == "live"
    assert record.worker_id == "w1"
    assert record.heartbeat_age_seconds is not None


def test_running_job_whose_worker_died_reports_stuck():
    """The state that used to be invisible."""
    stale = datetime.now(timezone.utc) - timedelta(seconds=HEARTBEAT_STALE_SECONDS + 60)
    record = _to_record(_row("b", "running", worker_id="w1", heartbeat_at=stale))
    assert record.liveness == "stuck", (
        "an abandoned generation still reports as a healthy running job — "
        "indistinguishable from one mid-flight, exactly the blind spot being closed"
    )


def test_queued_job_with_no_owner_reports_stuck():
    record = _to_record(_row("c", "queued", worker_id=None, heartbeat_at=None))
    assert record.liveness == "stuck"


def test_terminal_job_reports_terminal_not_stuck():
    record = _to_record(_row("d", "succeeded", worker_id=None, heartbeat_at=None))
    assert record.liveness == "terminal"


def test_status_response_schema_exposes_liveness():
    """The field must reach the wire, not stop at the record."""
    from app.features.plan_generation.api.schemas import JobStatusResponse

    for field in ("liveness", "worker_id", "heartbeat_age_seconds", "attempt_count"):
        assert field in JobStatusResponse.model_fields, (
            f"{field!r} is computed but never returned — the caller still cannot "
            "tell a live generation from a dead one"
        )


def test_route_actually_passes_liveness_through():
    """A field on the schema that the route never populates defaults silently."""
    from app.features.plan_generation.api import routes

    src = inspect.getsource(routes.get_plan_job)
    assert "liveness=record.liveness" in src, (
        "the route builds JobStatusResponse without liveness, so every job "
        "reports the 'unknown' default"
    )


def test_count_stuck_jobs_counts_only_the_dead(db):
    now = datetime.now(timezone.utc)
    db.add_all(
        [
            _row("live", "running", worker_id="w1", heartbeat_at=now),
            _row("dead", "running", worker_id="w1", heartbeat_at=now - timedelta(hours=2)),
            _row("orphan", "queued", worker_id=None, heartbeat_at=None),
            _row("done", "succeeded", worker_id=None, heartbeat_at=None),
        ]
    )
    db.commit()

    counts = count_stuck_jobs(db)
    assert counts["in_flight"] == 3
    assert counts["stuck"] == 2, f"stuck miscounted: {counts}"


def test_health_reports_plan_job_liveness():
    """/health must state the condition without anyone querying a specific job."""
    import app.main as main_mod

    src = inspect.getsource(main_mod)
    assert '"plan_jobs"' in src, (
        "/health does not report plan-job liveness, so a queue full of dead "
        "generations reads as a perfectly healthy platform"
    )
    assert "count_stuck_jobs" in src
