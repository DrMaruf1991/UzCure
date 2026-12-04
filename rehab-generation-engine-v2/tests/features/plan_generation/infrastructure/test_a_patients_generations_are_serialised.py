"""A patient's generation episodes and in-flight jobs are serialised (HX D T-1, H2-1.1, H2-5.3).

T-1 / H2-1.1: generation_episode read the patient's highest episode sequence and then wrote
sequence + 1. Two first submissions for one patient both read "none", both computed sequence 1, and
the second died on uq_generation_episode_sequence (or, without the index, two episodes claimed
position 1). The fix (before the v2 baseline): a transaction-scoped advisory lock per patient
(`_lock_patient_for_episode`) taken before the read, so the second submission reads what the first
wrote. Proven here on PostgreSQL with both sessions forced to the read-then-write window together.

H2-5.3: nothing kept a patient to one queued or running generation; v1130 made it the partial unique
index uq_plan_job_patient_single_flight (clinic_id, patient_id) over the active states, declared on the
model for SQLite too. Proven here on the file-backed SQLite schema every run has.
"""

from __future__ import annotations

import os
import threading
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401
from app.models.plan_generation_job import PlanGenerationJob
from tests.fixture_schema import create_tables

_PG = "sqlite" not in os.environ.get("DATABASE_URL", "sqlite:///")


def _job(patient_id: int, status: str = "queued") -> PlanGenerationJob:
    key = uuid.uuid4().hex
    return PlanGenerationJob(id=key, doctor_id=7, clinic_id=1, patient_id=patient_id, request_payload={},
                             request_hash=key, status=status)


@pytest.fixture
def jobs_db(tmp_path):

    engine = create_engine(f"sqlite:///{tmp_path / 'flight.db'}")
    create_tables(engine, [PlanGenerationJob.__table__])
    yield sessionmaker(bind=engine)
    engine.dispose()


def test_a_second_active_generation_for_one_patient_is_refused_by_the_database(jobs_db):
    with jobs_db() as s:
        s.add(_job(5))
        s.commit()
        s.add(_job(5, status="running"))
        with pytest.raises(IntegrityError):
            s.commit()
        s.rollback()
        # Another patient, and the same patient once the first is terminal, are not in flight.
        s.add(_job(6))
        s.commit()
        first = s.query(PlanGenerationJob).filter_by(patient_id=5).one()
        first.status = "succeeded"
        s.commit()
        s.add(_job(5))
        s.commit()
        assert s.query(PlanGenerationJob).filter_by(patient_id=5, status="queued").count() == 1


@pytest.mark.skipif(not _PG, reason="the episode lock is PostgreSQL's pg_advisory_xact_lock")
def test_two_first_submissions_for_one_patient_are_serialised(monkeypatch):
    from app.db.database import SessionLocal
    from app.models.plan_generation_episode import PlanGenerationEpisode
    from app.services import generation_episode as episodes
    from tests.support import ensure_patient_row, ensure_referenced_rows

    patient = 880_101
    with SessionLocal() as s:
        ensure_patient_row(s, patient_id=patient, clinic_id=1)
        ensure_referenced_rows(s, user_id=7, role="doctor")
        s.commit()

    # Hold every session inside the read-then-write window until both have read (or until the
    # other is shown to be waiting on the lock), so the race is forced, not hoped for.
    window = threading.Barrier(2, timeout=3)
    real_next = episodes._next_sequence

    def next_sequence(db, *, patient_id):
        value = real_next(db, patient_id=patient_id)
        try:
            window.wait()
        except threading.BrokenBarrierError:
            pass  # the other session is blocked before its read: the lock is working
        return value

    monkeypatch.setattr(episodes, "_next_sequence", next_sequence)
    results, errors = [], []

    def submit():
        try:
            with SessionLocal() as db:
                episode, attempt, opened = episodes.open_or_join(db, patient_id=patient, clinic_id=1, user_id=7)
                results.append((episode.sequence, attempt, opened))
                db.commit()
        except Exception as exc:  # noqa: BLE001 - the race's failure is the assertion below
            errors.append(repr(exc)[:300])

    threads = [threading.Thread(target=submit) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert errors == []
    # One opened episode 1; the other, serialised behind it, joined that same episode.
    assert sorted((sequence, opened) for sequence, _, opened in results) == [(1, False), (1, True)]
    with SessionLocal() as s:
        assert [e.sequence for e in s.query(PlanGenerationEpisode).filter_by(patient_id=patient)] == [1]
