"""A displaced worker must not advance a job it no longer owns.

Every terminal write in `SqlJobRepo` was already fenced on `worker_id`.
`update_progress` was the one write that was not -- it guarded only on
`status == 'running'`, and that cannot see displacement: once another worker
re-claims the row it IS running again.

Driven against the real repo, the consequence was two-fold. The displaced worker
was told to continue, so it made another frontier-rate call; and it overwrote the
live owner's `progress_step` with its own older stage, so the doctor's dial ran
BACKWARD while `liveness` still read `live`.

This asserts the real `SqlJobRepo`, not a double.
"""

from __future__ import annotations

import asyncio

import pytest

from app.db.database import SessionLocal, engine
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_call import PlanGenerationCall
from tests._reference_rows import seed
from tests.fixture_schema import create_tables

_TABLES = [PlanGenerationJob.__table__, PlanGenerationCall.__table__]


@pytest.fixture
def db():
    create_tables(engine, _TABLES)
    s = SessionLocal()
    seed(s, clinics=[1], users=[1])
    s.query(PlanGenerationJob).delete()
    s.commit()
    try:
        yield s
    finally:
        s.rollback()
        s.query(PlanGenerationJob).delete()
        s.commit()
        s.close()


def _job(db, owner: str, step: str = "evidence"):
    db.add(
        PlanGenerationJob(
            id="job-fence-1",
            doctor_id=1,
            clinic_id=1,
            status="running",
            worker_id=owner,
            progress_step=step,
            request_hash="h",
            request_payload={},
        )
    )
    db.commit()


def _me(monkeypatch, worker_id: str):
    import app.features.plan_generation.jobs.identity as ident

    monkeypatch.setattr(ident, "get_worker_id", lambda: worker_id)


def test_the_owner_can_still_advance_its_own_job(db, monkeypatch):
    _job(db, owner="worker-A")
    _me(monkeypatch, "worker-A")
    ok = asyncio.run(SqlJobRepo(db).update_progress(job_id="job-fence-1", step="authoring"))
    assert ok is True
    db.expire_all()
    assert db.get(PlanGenerationJob, "job-fence-1").progress_step == "authoring"


def test_a_displaced_worker_is_told_to_stop(db, monkeypatch):
    """The row is running -- for someone else. The status guard cannot see that."""
    _job(db, owner="worker-B", step="authoring")
    _me(monkeypatch, "worker-A")
    ok = asyncio.run(SqlJobRepo(db).update_progress(job_id="job-fence-1", step="evidence"))
    assert ok is False, "the displaced worker was told to keep spending"


def test_the_doctors_dial_cannot_run_backward(db, monkeypatch):
    """The live owner's stage must survive a displaced worker's report."""
    _job(db, owner="worker-B", step="authoring")
    _me(monkeypatch, "worker-A")
    asyncio.run(SqlJobRepo(db).update_progress(job_id="job-fence-1", step="evidence"))
    db.expire_all()
    assert db.get(PlanGenerationJob, "job-fence-1").progress_step == "authoring", (
        "the displaced worker overwrote the live owner's stage"
    )


def test_a_cancelled_job_still_stops_its_owner(db, monkeypatch):
    """The fence must not weaken the cancellation it was built on."""
    _job(db, owner="worker-A")
    row = db.get(PlanGenerationJob, "job-fence-1")
    row.status = "cancelled"
    db.commit()
    _me(monkeypatch, "worker-A")
    ok = asyncio.run(SqlJobRepo(db).update_progress(job_id="job-fence-1", step="authoring"))
    assert ok is False


def test_a_zombie_cannot_erase_a_finished_jobs_cost(db, monkeypatch):
    """`record_usage` was the other unfenced write on this row.

    A displaced worker's cancelled task still runs its `finally:`, which calls
    record_usage with its own empty totals. Landing on a row another worker
    completed, it wrote cost 0.0 and stage_usage NULL onto a finished -- possibly
    already approved -- plan.
    """
    _job(db, owner="worker-B")
    row = db.get(PlanGenerationJob, "job-fence-1")
    row.status = "succeeded"
    row.estimated_cost_usd = 4.21
    db.commit()

    _me(monkeypatch, "worker-A")          # the displaced one
    asyncio.run(
        SqlJobRepo(db).record_usage(
            job_id="job-fence-1",
            totals={"input_tokens": 0, "output_tokens": 0, "estimated_cost_usd": 0.0},
        )
    )
    db.expire_all()
    assert float(db.get(PlanGenerationJob, "job-fence-1").estimated_cost_usd) == 4.21, (
        "a worker that no longer owns the row erased the real run's cost"
    )


def test_the_owner_can_still_record_its_own_usage(db, monkeypatch):
    _job(db, owner="worker-A")
    row = db.get(PlanGenerationJob, "job-fence-1")
    row.status = "succeeded"
    db.commit()

    _me(monkeypatch, "worker-A")
    asyncio.run(
        SqlJobRepo(db).record_usage(
            job_id="job-fence-1",
            totals={"input_tokens": 10, "output_tokens": 5, "estimated_cost_usd": 1.25},
        )
    )
    db.expire_all()
    assert float(db.get(PlanGenerationJob, "job-fence-1").estimated_cost_usd) == 1.25
