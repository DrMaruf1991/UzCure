"""The DB allows at most ONE live assignment per (doctor, patient, clinic).

/assign already refuses to create a second live assignment in code, but nothing
stopped a race or a future path from writing a duplicate. A partial UNIQUE index
(over live rows only: status='active' AND episode_ended_at IS NULL) makes two
concurrent live assignments for the same pair impossible at the database.

Reproduce-first: before the index exists, test_two_live_assignments_rejected
FAILS (both rows commit) — proving the DB accepted duplicate live assignments.
Ended rows are unconstrained, so re-assigning a patient whose episode closed is
still allowed (history accumulates).
"""
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.database import Base
from app.models.doctor_patient import DoctorPatient
from tests.conftest_sqlite_helper import create_all_sqlite_safe, drop_all_sqlite_safe

engine = create_engine(
    "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
)
Session = sessionmaker(bind=engine)


def _live(**kw):
    base = dict(
        doctor_id=1, patient_id=1, clinic_id=1, role="primary", status="active", episode_ended_at=None
    )
    base.update(kw)
    return DoctorPatient(**base)


def test_two_live_assignments_for_same_pair_rejected():
    create_all_sqlite_safe(engine, Base)
    db = Session()
    db.add(_live())
    db.add(_live())  # same (doctor, patient, clinic), both live
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    db.close()
    drop_all_sqlite_safe(engine, Base)


def test_ended_plus_new_live_is_allowed():
    """History: a closed episode plus a fresh live assignment for the same pair
    is fine — the partial index covers live rows only."""
    create_all_sqlite_safe(engine, Base)
    db = Session()
    db.add(_live(status="inactive", episode_ended_at=datetime.now(timezone.utc)))  # closed
    db.add(_live())  # new live
    db.commit()  # must not raise
    assert db.query(DoctorPatient).count() == 2
    db.close()
    drop_all_sqlite_safe(engine, Base)


def test_live_assignments_to_different_pairs_are_allowed():
    create_all_sqlite_safe(engine, Base)
    db = Session()
    db.add(_live(patient_id=1))
    db.add(_live(patient_id=2))  # different patient
    db.add(_live(doctor_id=2))  # different doctor
    db.commit()  # must not raise
    assert db.query(DoctorPatient).count() == 3
    db.close()
    drop_all_sqlite_safe(engine, Base)
