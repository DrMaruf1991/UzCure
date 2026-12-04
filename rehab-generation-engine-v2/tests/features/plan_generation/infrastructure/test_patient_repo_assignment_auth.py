"""SqlPatientRepo.doctor_has_patient — the plan-generation authorization gate.

A doctor may only generate a plan for a patient they are CURRENTLY assigned to.
The gate must agree with the rest of the system (notifications, plan reads) which
all key off DoctorPatient.status == "active". A revoked (completed) or not-yet-live
(inactive) assignment must NOT authorize generation — otherwise a doctor with no
active relation could generate a plan whose patient's alarms then resolve to no
active doctor and silently drop.
"""

import asyncio

import pytest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.database import Base
import app.db.database as shared_database
from tests.conftest_sqlite_helper import create_all_sqlite_safe
from app.models.patient import Patient
from app.models.doctor_patient import DoctorPatient
from app.models.clinic import Clinic
from app.models.user import User
import app.features.plan_generation.infrastructure.patient_repo as patient_repo_mod
from app.features.plan_generation.infrastructure.patient_repo import SqlPatientRepo


@pytest.fixture()
def db():
    # A private database per test. On the process-wide test engine each test's
    # committed patient (user 7777, clinic 1) outlived it, and the next test's
    # identical enrollment collided with the database-held identity
    # (patients user_id+clinic_id unique, v1211) - an order-dependent failure.
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_all_sqlite_safe(engine, Base)
    assert engine is not shared_database.engine
    session = sessionmaker(bind=engine)()
    try:
        # This test owns its complete relational fixture. Relying on clinic/user
        # rows left by another test hid invalid FK setup under SQLite and failed
        # when the same contract ran against PostgreSQL.
        session.merge(
            Clinic(id=1, name="Assignment contract clinic", slug="assignment-contract")
        )
        for user in (
            User(id=_DOCTOR_ID, role="doctor", phone_verified=True),
            User(id=7777, role="patient", phone_verified=True),
            User(id=7778, role="patient", phone_verified=True),
        ):
            session.merge(user)
        session.commit()
        yield session
    finally:
        session.rollback()
        session.close()
        engine.dispose()


@pytest.fixture(autouse=True)
def _inline_db_thread(monkeypatch):
    # doctor_has_patient wraps its query in db_in_thread (a thread-pool hop for the
    # prod async path). Run it inline so the SQLite test session stays on one thread;
    # the real query + status filter are still exercised.
    async def _inline(func):
        return func()

    monkeypatch.setattr(patient_repo_mod, "db_in_thread", _inline)


_DOCTOR_ID = 501


def _seed(db, *, status):
    pat = Patient(user_id=7777, clinic_id=1, enrollment_status="active")
    db.add(pat)
    db.flush()
    db.add(
        DoctorPatient(
            clinic_id=1,
            patient_id=pat.id,
            doctor_id=_DOCTOR_ID,
            role="specialist",
            status=status,
        )
    )
    db.commit()
    return pat


def _has(db, pat):
    repo = SqlPatientRepo(db)
    return asyncio.run(
        repo.doctor_has_patient(doctor_id=_DOCTOR_ID, patient_id=pat.id, clinic_id=1)
    )


def test_active_assignment_authorizes_generation(db):
    pat = _seed(db, status="active")
    assert _has(db, pat) is True


def test_completed_assignment_does_not_authorize_generation(db):
    # Assignment was revoked (admin unassign sets status="completed"). The doctor is
    # no longer this patient's doctor and must not be able to generate for them.
    pat = _seed(db, status="completed")
    assert _has(db, pat) is False


def test_inactive_assignment_does_not_authorize_generation(db):
    pat = _seed(db, status="inactive")
    assert _has(db, pat) is False


def test_no_assignment_does_not_authorize_generation(db):
    pat = Patient(user_id=7778, clinic_id=1, enrollment_status="active")
    db.add(pat)
    db.commit()
    assert _has(db, pat) is False
