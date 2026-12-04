"""DB-enforced invariants for clinic membership and certification, reproduce-first.

1. DoctorClinicMembership: status='active' => left_at IS NULL. get_active_doctor_
   membership (deps/tenant.py) gates clinic authorization on status='active'
   alone, so a stale 'active' membership with a set left_at would let a departed
   doctor keep acting in the clinic. The code sets the two together; this makes
   the inconsistency impossible.
2. Certification: is_verified => verified_at IS NOT NULL. A "verified" record
   with no verification time is meaningless / unauditable.

Run before the constraints exist and the "rejected" tests FAIL (the invalid rows
commit) — proving the DB accepted the inconsistency.
"""
from datetime import datetime, timezone, date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.database import Base
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.certification import Certification
from tests.conftest_sqlite_helper import create_all_sqlite_safe, drop_all_sqlite_safe

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Session = sessionmaker(bind=engine)


def _mem(**kw):
    base = dict(doctor_user_id=1, clinic_id=1, status="active", left_at=None)
    base.update(kw)
    return DoctorClinicMembership(**base)


def _cert(**kw):
    base = dict(
        user_id=1, certification_name="RN", issuing_body="MoH",
        issue_date=date(2026, 1, 1), is_verified=False, verified_at=None,
    )
    base.update(kw)
    return Certification(**base)


def test_active_membership_with_left_at_is_rejected():
    create_all_sqlite_safe(engine, Base)
    db = Session()
    db.add(_mem(status="active", left_at=datetime.now(timezone.utc)))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback(); db.close(); drop_all_sqlite_safe(engine, Base)


def test_left_and_suspended_memberships_accepted():
    create_all_sqlite_safe(engine, Base)
    db = Session()
    db.add(_mem(doctor_user_id=1, clinic_id=1, status="active", left_at=None))
    db.add(_mem(doctor_user_id=2, clinic_id=1, status="left", left_at=datetime.now(timezone.utc)))
    db.add(_mem(doctor_user_id=3, clinic_id=1, status="suspended", left_at=datetime.now(timezone.utc)))
    db.commit()
    assert db.query(DoctorClinicMembership).count() == 3
    db.close(); drop_all_sqlite_safe(engine, Base)


def test_verified_certification_without_timestamp_is_rejected():
    create_all_sqlite_safe(engine, Base)
    db = Session()
    db.add(_cert(is_verified=True, verified_at=None))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback(); db.close(); drop_all_sqlite_safe(engine, Base)


def test_verified_and_unverified_certifications_accepted():
    create_all_sqlite_safe(engine, Base)
    db = Session()
    db.add(_cert(user_id=1, is_verified=False, verified_at=None))
    db.add(_cert(user_id=2, is_verified=True, verified_at=datetime.now(timezone.utc)))
    db.commit()
    assert db.query(Certification).count() == 2
    db.close(); drop_all_sqlite_safe(engine, Base)
