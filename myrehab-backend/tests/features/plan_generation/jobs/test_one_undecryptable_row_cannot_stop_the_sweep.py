"""One running row that cannot be decrypted no longer stops orphan recovery (review M2).

The sweep loaded whole rows for every running job, every minute, in every
process, and decrypted each payload again only to discard it. One row a slot
could not decrypt (a key mid-rotation, a corrupt row) made every sweep raise,
and recovery stopped for every job in that process. It reads the six columns
it decides on; the worker that claims a job reads its payload.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.db.database import Base
from app.features.plan_generation.jobs.recovery import recover_orphaned_jobs
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        engine, tables=[PlanGenerationJob.__table__, PlanGenerationEvent.__table__]
    )
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def test_an_undecryptable_running_row_does_not_stop_another_orphans_recovery(db):
    for job_id in ("unreadable", "orphan"):
        db.add(
            PlanGenerationJob(
                id=job_id,
                doctor_id=1,
                clinic_id=1,
                status="running",
                progress_step="author_grounded_rehabilitation_plan",
                request_payload={"case_history_text": "x"},
                request_hash=f"h_{job_id}",
                created_at=datetime.now(timezone.utc),
            )
        )
    db.commit()
    db.execute(
        text("UPDATE plan_generation_jobs SET request_payload = 'x' WHERE id = 'unreadable'")
    )
    db.commit()
    db.expire_all()
    scheduled: list[tuple[str, dict]] = []

    result = recover_orphaned_jobs(
        db,
        schedule=lambda job_id, payload: scheduled.append((job_id, payload)),
        statuses=("running",),
    )

    assert "orphan" in result.resumed
    assert ("orphan", {}) in scheduled, "the worker reads the payload of the job it claims"
    status = db.execute(text("SELECT status FROM plan_generation_jobs WHERE id = 'orphan'"))
    assert status.scalar() == "queued"
