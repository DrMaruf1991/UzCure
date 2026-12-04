"""The DB itself enforces "active only while episode open".

This is the systematic guard for the whole "assigned but ended" bug class: the
CheckConstraint on DoctorPatient means the database — not luck, not a reviewer —
rejects any write that would recreate the inconsistent state, on every request.
This test asserts that enforcement (it does NOT relax check constraints).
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


def _row(**kw):
    base = dict(
        doctor_id=1,
        patient_id=1,
        clinic_id=1,
        role="primary",
        status="active",
        episode_ended_at=None,
    )
    base.update(kw)
    return DoctorPatient(**base)


def test_active_assignment_with_ended_episode_is_rejected():
    create_all_sqlite_safe(engine, Base)
    db = Session()
    db.add(_row(status="active", episode_ended_at=datetime.now(timezone.utc)))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    db.close()
    drop_all_sqlite_safe(engine, Base)


def test_valid_lifecycle_states_are_accepted():
    create_all_sqlite_safe(engine, Base)
    db = Session()
    ended = datetime.now(timezone.utc)
    db.add(_row(patient_id=1, status="active", episode_ended_at=None))  # live
    db.add(_row(patient_id=2, status="inactive", episode_ended_at=ended))  # ended
    db.add(_row(patient_id=3, status="completed", episode_ended_at=ended))  # ended
    db.add(_row(patient_id=4, status="transferred", episode_ended_at=ended))  # ended
    db.commit()  # must not raise
    assert db.query(DoctorPatient).count() == 4
    db.close()
    drop_all_sqlite_safe(engine, Base)


def test_updating_a_live_row_to_ended_without_closing_status_is_rejected():
    """The realistic recurrence path: a future code change sets episode_ended_at
    but forgets the terminal status. The DB refuses it."""
    create_all_sqlite_safe(engine, Base)
    db = Session()
    row = _row(status="active", episode_ended_at=None)
    db.add(row)
    db.commit()
    row.episode_ended_at = datetime.now(timezone.utc)  # ended, but status left 'active'
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    db.close()
    drop_all_sqlite_safe(engine, Base)
