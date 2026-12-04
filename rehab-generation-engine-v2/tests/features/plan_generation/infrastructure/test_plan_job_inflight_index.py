"""Partial UNIQUE index `uq_plan_job_inflight_hash` — the DB-layer backstop for
server-enforced idempotency (audit E3).

At most ONE queued|running job may exist per (doctor_id, clinic_id,
request_hash), so a concurrent identical submit collides at the DB instead of
starting — and billing — a second full generation. Terminal jobs are outside
the predicate, so a deliberate re-generation after the first finishes is never
blocked. Runs on SQLite (partial indexes are supported there too), so the guard
holds in the default test job, not only on Postgres.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy.exc import IntegrityError

from app.db.database import SessionLocal, engine
from app.models.plan_generation_job import PlanGenerationJob
from tests._reference_rows import seed
from tests.fixture_schema import create_tables

_DID = 90901
_CID = 5


@pytest.fixture
def db():
    create_tables(engine, [PlanGenerationJob.__table__])
    session = SessionLocal()
    seed(session, clinics=[_CID], users=[_DID])
    session.query(PlanGenerationJob).filter(PlanGenerationJob.doctor_id == _DID).delete()
    session.commit()
    try:
        yield session
    finally:
        session.rollback()
        session.query(PlanGenerationJob).filter(PlanGenerationJob.doctor_id == _DID).delete()
        session.commit()
        session.close()


def _add(db, *, id_, status, request_hash="H"):
    job = PlanGenerationJob(
        id=id_,
        doctor_id=_DID,
        clinic_id=_CID,
        request_payload={"patient_id": 1},
        request_hash=request_hash,
        status=status,
        progress_step=status,
        created_at=datetime.now(timezone.utc),
        edit_count=0,
    )
    db.add(job)
    db.commit()
    return id_


def test_second_inflight_duplicate_rejected(db):
    _add(db, id_="j1", status="queued")
    with pytest.raises(IntegrityError):
        _add(db, id_="j2", status="running")  # same hash, in-flight → collide
    db.rollback()


def test_reroll_after_terminal_allowed(db):
    _add(db, id_="j1", status="queued")
    db.query(PlanGenerationJob).filter_by(id="j1").update({"status": "succeeded"})
    db.commit()
    # Same hash again once the first is terminal → allowed (re-generation).
    _add(db, id_="j2", status="queued")
    assert db.query(PlanGenerationJob).filter_by(request_hash="H").count() == 2


def test_distinct_input_concurrent_allowed(db):
    _add(db, id_="j1", status="queued", request_hash="A")
    _add(db, id_="j2", status="running", request_hash="B")
    assert db.query(PlanGenerationJob).filter(PlanGenerationJob.doctor_id == _DID).count() == 2


def test_two_terminal_duplicates_allowed(db):
    """The predicate only covers in-flight rows — history keeps every attempt."""
    _add(db, id_="j1", status="failed")
    _add(db, id_="j2", status="failed")
    _add(db, id_="j3", status="cancelled")
    assert db.query(PlanGenerationJob).filter(PlanGenerationJob.doctor_id == _DID).count() == 3
