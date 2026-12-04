"""Every approval-lifecycle write re-checks the job's status in SQL
(program C7, durability review F5): a racing approve and reject cannot
overwrite each other's terminal state."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.features.plan_generation.domain import JobNotApprovable
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from tests.fixture_schema import create_tables


@pytest.fixture
def db():
    # StaticPool + check_same_thread=False: SqlJobRepo writes through db_in_thread.
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    from app.models.notification import Notification

    # Approving, rejecting or cancelling a job closes its notices (E1-7).
    create_tables(
        engine, [PlanGenerationEvent.__table__, PlanGenerationJob.__table__, Notification.__table__]
    )
    session = sessionmaker(bind=engine)()
    yield session
    session.close()
    engine.dispose()


def _job(db, status: str) -> None:
    db.add(
        PlanGenerationJob(
            id="review-job",
            doctor_id=7,
            clinic_id=1,
            patient_id=1,
            request_payload={},
            request_hash="review",
            status=status,
            created_at=datetime.now(timezone.utc),
        )
    )
    db.commit()


def test_a_reject_cannot_overwrite_an_approval_in_progress(db):
    _job(db, "approving")
    with pytest.raises(JobNotApprovable):
        asyncio.run(
            SqlJobRepo(db).mark_rejected(
                job_id="review-job", doctor_id=7, clinic_id=1, rejection_reason="late reject"
            )
        )
    db.expire_all()
    assert db.get(PlanGenerationJob, "review-job").status == "approving"


def test_an_approval_cannot_overwrite_a_rejection(db):
    _job(db, "rejected")
    with pytest.raises(JobNotApprovable):
        asyncio.run(
            SqlJobRepo(db).mark_approved(job_id="review-job", doctor_id=7, clinic_id=1, plan_id=5)
        )
    db.expire_all()
    row = db.get(PlanGenerationJob, "review-job")
    assert (row.status, row.plan_id) == ("rejected", None)


def test_an_approval_lands_on_its_own_claim(db):
    _job(db, "approving")
    asyncio.run(
        SqlJobRepo(db).mark_approved(job_id="review-job", doctor_id=7, clinic_id=1, plan_id=5)
    )
    db.expire_all()
    row = db.get(PlanGenerationJob, "review-job")
    assert (row.status, row.plan_id) == ("approved", 5)
    assert (
        db.query(PlanGenerationEvent)
        .filter_by(job_id="review-job", from_state="approving", to_state="approved")
        .count()
        == 1
    )
