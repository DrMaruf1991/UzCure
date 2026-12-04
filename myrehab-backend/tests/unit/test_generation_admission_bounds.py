"""Direct repository admission/transition contracts; PostgreSQL security tested separately."""

import asyncio
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.database import Base
from app.features.plan_generation.infrastructure import admission
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_episode import PlanGenerationEpisode
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob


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
    Base.metadata.create_all(
        engine,
        tables=[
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


def test_direct_writer_requires_explicit_capacity_and_rolls_back(db, capacity):
    capacity.PLAN_GENERATION_ADMISSION_GLOBAL_LIMIT = None
    with pytest.raises(admission.GenerationCapacityNotConfigured):
        create(db)
    assert db.query(PlanGenerationJob).count() == 0
    assert db.query(PlanGenerationEvent).count() == 0
    assert not db.dirty and not db.new


def test_global_and_clinic_bounds_are_independent_and_terminal_releases(db, capacity):
    first = create(db)
    create(db)
    with pytest.raises(admission.GenerationAdmissionError):
        create(db)
    create(db, 2)
    create(db, 2)
    with pytest.raises(admission.GenerationAdmissionError):
        create(db, 3)
    assert db.query(PlanGenerationJob).count() == 4
    assert asyncio.run(
        SqlJobRepo(db).fail_unclaimed(
            job_id=first.job_id, code="PROCESS_RESTART", message="Isolated fixture"
        )
    )
    create(db)
    assert (
        db.query(PlanGenerationJob)
        .filter(PlanGenerationJob.status.in_(("queued", "running")))
        .count()
        == 4
    )


def test_manual_retry_cannot_bypass_capacity_and_replay_never_reserves_twice(db, capacity):
    first = create(db)
    assert asyncio.run(
        SqlJobRepo(db).fail_unclaimed(
            job_id=first.job_id, code="PROCESS_RESTART", message="Isolated fixture"
        )
    )
    create(db)
    other = create(db)
    before_events = db.query(PlanGenerationEvent).count()
    with pytest.raises(admission.GenerationAdmissionError):
        asyncio.run(
            SqlJobRepo(db).requeue_for_manual_retry(
                job_id=first.job_id, doctor_id=1, clinic_id=1, max_manual_retries=2
            )
        )
    assert db.get(PlanGenerationJob, first.job_id).status == "failed"
    assert db.query(PlanGenerationEvent).count() == before_events
    assert asyncio.run(
        SqlJobRepo(db).fail_unclaimed(
            job_id=other.job_id, code="PROCESS_RESTART", message="Isolated fixture"
        )
    )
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
        == 2
    )


@pytest.mark.parametrize(
    "global_limit,clinic_limit,retry",
    [(None, 2, 1), (4, None, 1), (4, 2, None), (4, 5, 1), (0, 2, 1), (4, 0, 1), (4, 2, 0)],
)
def test_unset_partial_or_invalid_configuration_never_reports_configured(
    capacity, global_limit, clinic_limit, retry
):
    capacity.PLAN_GENERATION_ADMISSION_GLOBAL_LIMIT = global_limit
    capacity.PLAN_GENERATION_ADMISSION_CLINIC_LIMIT = clinic_limit
    capacity.PLAN_GENERATION_ADMISSION_RETRY_AFTER_SECONDS = retry
    assert not admission.capacity_configuration()["configured"]
