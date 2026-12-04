"""Direct repository admission contracts; PostgreSQL security tested separately.

NEVER-FAIL (owner 2026-10-04, e1/e2): the bound is watched, never a refusal.
Every request is recorded and waits `queued`; the operator is alerted."""

import asyncio
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.features.plan_generation.infrastructure import admission
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_episode import PlanGenerationEpisode
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from tests.fixture_schema import create_tables


@pytest.fixture
def capacity(monkeypatch):
    config = SimpleNamespace(
        PLAN_GENERATION_ADMISSION_GLOBAL_LIMIT=4,
        PLAN_GENERATION_ADMISSION_CLINIC_LIMIT=2,
        PLAN_GENERATION_ADMISSION_RETRY_AFTER_SECONDS=3,
    )
    monkeypatch.setattr(admission, "get_settings", lambda: config)
    return config


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(
        engine,
        [
            model.__table__
            for model in (
                PlanGenerationEpisode,
                PlanGenerationJob,
                PlanGenerationEvent,
                PlanGenerationCall,
            )
        ],
    )
    with Session(engine) as session:
        yield session
    engine.dispose()


def create(db, clinic=1):
    return asyncio.run(
        SqlJobRepo(db).create(
            doctor_id=clinic, clinic_id=clinic, request_payload={}, request_hash=uuid.uuid4().hex
        )
    )


def _alerts(caplog, code):
    return [r.getMessage() for r in caplog.records if f"code={code}" in r.getMessage()]


def test_unconfigured_capacity_accepts_the_job_and_alerts_the_operator(db, capacity, caplog):
    capacity.PLAN_GENERATION_ADMISSION_GLOBAL_LIMIT = None
    with caplog.at_level("ERROR"):
        job = create(db)
    assert db.get(PlanGenerationJob, job.job_id).status == "queued"
    assert _alerts(caplog, "GENERATION_CAPACITY_NOT_CONFIGURED")


def test_over_the_global_and_clinic_bounds_every_job_is_accepted_and_waits(db, capacity, caplog):
    create(db)
    create(db)
    with caplog.at_level("ERROR"):
        third = create(db)  # clinic 1 over its bound of 2
    assert db.get(PlanGenerationJob, third.job_id).status == "queued"
    assert any("bound=clinic_full" in line for line in _alerts(caplog, "GENERATION_QUEUE_OVER_CAPACITY"))
    create(db, 2)
    caplog.clear()
    with caplog.at_level("ERROR"):
        create(db, 3)  # global bound of 4 already reached
    assert any("bound=global_full" in line for line in _alerts(caplog, "GENERATION_QUEUE_OVER_CAPACITY"))
    assert (
        db.query(PlanGenerationJob).filter(PlanGenerationJob.status == "queued").count() == 5
    )


def test_a_manual_retry_over_the_bound_is_accepted_and_replay_never_reserves_twice(db, capacity):
    first = create(db)
    assert asyncio.run(
        SqlJobRepo(db).fail_unclaimed(
            job_id=first.job_id, code="PROCESS_RESTART", message="Isolated fixture"
        )
    )
    create(db)
    create(db)
    assert (
        asyncio.run(
            SqlJobRepo(db).requeue_for_manual_retry(
                job_id=first.job_id, doctor_id=1, clinic_id=1, max_manual_retries=2
            )
        )
        == "queued"
    )
    capacity.PLAN_GENERATION_ADMISSION_GLOBAL_LIMIT = None
    assert (
        asyncio.run(
            SqlJobRepo(db).requeue_for_manual_retry(
                job_id=first.job_id, doctor_id=1, clinic_id=1, max_manual_retries=2
            )
        )
        == "already_queued"
    )
    assert (
        db.query(PlanGenerationJob)
        .filter(PlanGenerationJob.status.in_(("queued", "running")))
        .count()
        == 3
    )
