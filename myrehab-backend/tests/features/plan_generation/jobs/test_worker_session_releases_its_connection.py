"""Every read on a generation's long-lived session hands its connection back
(durability review F2). SQLite cannot show pg_stat_activity, but it can show
whether the Session still holds a transaction, which is the same fact."""

from __future__ import annotations

import asyncio
import threading

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 - registers every mapper the models refer to
from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo
from app.features.plan_generation.jobs.recovery_budget import continuation_seconds_remaining
from app.features.plan_generation.jobs.worker import (
    _claimed_attempt_no,
    _prior_physical_calls,
    _released,
)
from app.models.exercise_library import ExerciseLibrary
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from tests.fixture_schema import create_tables


@pytest.fixture
def db():
    # StaticPool + check_same_thread=False: the repositories read through
    # db_in_thread, so the session is touched from an executor thread.
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(
        engine,
        [
            ExerciseLibrary.__table__,
            PlanGenerationJob.__table__,
            PlanGenerationEvent.__table__,
            PlanGenerationCall.__table__,
        ],
    )
    session = sessionmaker(bind=engine)()
    session.add(
        ExerciseLibrary(
            exercise_id="EX-1", canonical_name="Heel slide", specialty="ortho", is_active=True, approval_status="approved"
        )
    )
    session.add(
        PlanGenerationJob(
            id="job-1",
            doctor_id=1,
            clinic_id=1,
            request_payload={},
            request_hash="h",
            status="running",
            attempt_count=2,
        )
    )
    session.commit()
    yield session
    session.close()
    engine.dispose()


@pytest.mark.asyncio
async def test_a_registry_read_ends_its_transaction(db):
    repo = SqlExerciseRepo(db)
    vocabulary = await repo.vocabulary()
    assert vocabulary.specialties == ("ortho",)
    assert not db.in_transaction()
    exercise = await repo.get(exercise_id="EX-1")
    assert exercise is not None and exercise.canonical_name == "Heel slide"
    assert not db.in_transaction()


@pytest.mark.asyncio
async def test_reading_the_claimed_attempt_ends_its_transaction(db):
    assert await _claimed_attempt_no(db, "job-1") == 2
    assert not db.in_transaction()


@pytest.mark.asyncio
async def test_reading_prior_calls_ends_its_transaction(db):
    # This read runs after the claim and before set_current_clinic; with the
    # RLS bridge gone, a transaction it left open would carry into the
    # generation's first reads without app.clinic_id.
    assert await _prior_physical_calls(db, "job-1") == 0
    assert not db.in_transaction()


def test_a_released_read_ends_its_transaction(db):
    assert _released(db, lambda: continuation_seconds_remaining(db, "job-1")) is None
    assert not db.in_transaction()


@pytest.mark.asyncio
async def test_concurrent_evidence_lookups_each_use_their_own_session(monkeypatch):
    from app.db import database
    from app.features.plan_generation.infrastructure.evidence_retriever import (
        build_evidence_retriever,
    )
    from app.services import cached_evidence_store

    opened: list[object] = []
    closed: list[object] = []

    class _Session:
        def __enter__(self):
            opened.append(self)
            return self

        def __exit__(self, *exc_info):
            closed.append(self)
            return False

    seen: list[tuple[int, int]] = []

    def lookup(session, condition, intervention, **kwargs):
        seen.append((id(session), threading.get_ident()))
        return None

    monkeypatch.setattr(database, "SessionLocal", _Session)
    monkeypatch.setattr(cached_evidence_store, "get_cached_evidence", lookup)
    retriever = build_evidence_retriever(object())
    await asyncio.gather(
        *(retriever._cache_lookup(f"condition {index}", "rehabilitation") for index in range(3))
    )
    assert len(opened) == 3, "three concurrent lookups must not share one Session"
    assert {id(session) for session in closed} == {id(session) for session in opened}
    assert len({session_id for session_id, _ in seen}) == 3
