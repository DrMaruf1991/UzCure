"""An enqueue writes the job row before the event that describes it.

Staging, 2026-09-15: every `POST /plans/jobs` returned 500.

    psycopg2.errors.InsufficientPrivilege: new row violates row-level security
    policy for table "plan_generation_events"

`plan_generation_events` has no foreign key to `plan_generation_jobs` (v1132 —
these tables carry only `job_id`), so SQLAlchemy's unit of work sees no
dependency between the two INSERTs and may emit the event first. The event's
RLS policy admits a row only when its `job_id` already resolves to a job in
`app.clinic_id`, so in that order PostgreSQL refuses it.

Proven on staging as the app's own role, both transactions rolled back:

    SET LOCAL app.clinic_id = '1';
    INSERT INTO plan_generation_events ... ('rls-probe-a', ...);   -- ERROR
    INSERT INTO plan_generation_jobs   ... ('rls-probe-b', ...);   -- ok
    INSERT INTO plan_generation_events ... ('rls-probe-b', ...);   -- ok

The policy is right; the order was wrong. This test pins the order, because the
condition that catches it in production cannot be reproduced here: the policy's
first clause allows everything when `app.clinic_id` is unset, which it is on
SQLite and in every PG test that does not set it. That is exactly why a
release-blocking defect reached staging with the suite green.
"""

from __future__ import annotations

import pytest
from sqlalchemy import event

from app.db.database import SessionLocal, engine
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.models.clinic import Clinic
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import AiSuggestedExercise, PlanGenerationJob
from app.models.user import User
from tests.fixture_schema import create_tables


@pytest.fixture
def db():
    create_tables(
        engine,
        [
            PlanGenerationJob.__table__,
            PlanGenerationEvent.__table__,
            AiSuggestedExercise.__table__,
            Clinic.__table__,
            User.__table__,
        ],
    )
    session = SessionLocal()
    if session.get(Clinic, 1) is None:
        session.add(Clinic(id=1, name="Insert order", slug="insert-order"))
    if session.get(User, 1) is None:
        session.add(
            User(id=1, role="doctor", is_active=True, hashed_password="not-a-login-credential")
        )
    session.commit()
    yield session
    session.rollback()
    session.query(PlanGenerationEvent).delete()
    session.query(PlanGenerationJob).delete()
    session.commit()
    session.close()


@pytest.fixture
def insert_order():
    """The tables INSERTed, in the order the database was asked to do it."""
    seen: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        head = " ".join(statement.split()[:3]).upper()
        if head.startswith("INSERT INTO"):
            seen.append(statement.split()[2].strip('"'))

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", record)


@pytest.mark.asyncio
async def test_the_job_is_inserted_before_its_enqueued_event(db, insert_order):
    repo = SqlJobRepo(db)
    await repo.create(
        doctor_id=1,
        clinic_id=1,
        request_payload={"case": "insert order"},
        request_hash="hash-insert-order",
    )

    assert "plan_generation_jobs" in insert_order, insert_order
    assert "plan_generation_events" in insert_order, insert_order
    assert insert_order.index("plan_generation_jobs") < insert_order.index(
        "plan_generation_events"
    ), (
        "the event was written before its job; under RLS PostgreSQL refuses it, "
        f"because the job_id resolves to nothing yet. Order was: {insert_order}"
    )
