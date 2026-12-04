"""The DB enforces "an enrolled (active) patient has not been discharged".

Systematic guard: enrollment_status='active' must imply discharged_at IS NULL —
the code sets the two together, but nothing stopped a stale/legacy row (or a
future code change) from leaving an 'active' patient with a discharge timestamp,
which every `enrollment_status == 'active'` query would then wrongly treat as
enrolled. This asserts the CheckConstraint that makes that state impossible.

Reproduce-first: run this before the constraint exists and
test_active_enrollment_with_discharge_is_rejected FAILS (the invalid row commits
with no error) — proving the DB accepted the inconsistency.
"""
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.database import Base
from app.models.patient import Patient
from tests.conftest_sqlite_helper import create_all_sqlite_safe, drop_all_sqlite_safe

engine = create_engine(
    "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
)
Session = sessionmaker(bind=engine)


def _patient(**kw):
    base = dict(clinic_id=1, enrollment_status="active", discharged_at=None)
    base.update(kw)
    return Patient(**base)


def test_active_enrollment_with_discharge_is_rejected():
    create_all_sqlite_safe(engine, Base)
    db = Session()
    db.add(_patient(enrollment_status="active", discharged_at=datetime.now(timezone.utc)))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    db.close()
    drop_all_sqlite_safe(engine, Base)


def test_valid_enrollment_states_are_accepted():
    create_all_sqlite_safe(engine, Base)
    db = Session()
    db.add(_patient(clinic_id=1, enrollment_status="active", discharged_at=None))  # enrolled
    db.add(
        _patient(
            clinic_id=1,
            enrollment_status="discharged",
            discharged_at=datetime.now(timezone.utc),
        )
    )  # discharged
    db.commit()  # must not raise
    assert db.query(Patient).count() == 2
    db.close()
    drop_all_sqlite_safe(engine, Base)


def test_reactivating_without_clearing_discharge_is_rejected():
    """The realistic recurrence: a future path flips status back to 'active' but
    forgets to clear discharged_at. The DB refuses it."""
    create_all_sqlite_safe(engine, Base)
    db = Session()
    p = _patient(enrollment_status="discharged", discharged_at=datetime.now(timezone.utc))
    db.add(p)
    db.commit()
    p.enrollment_status = "active"  # re-enrolled, but discharged_at left set
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    db.close()
    drop_all_sqlite_safe(engine, Base)
