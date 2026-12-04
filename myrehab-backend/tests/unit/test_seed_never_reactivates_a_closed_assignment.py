"""The test-account seed must not reopen a doctor-patient episode the product closed.

Every boot on staging logged `[test_users] Seed failed (non-fatal): ...
ck_doctor_patient_active_episode_open` and rolled the whole account graph
back: the seed did `link.status = "active"` on a row whose episode had ended
(the test patient had been soft-deleted, ended_reason patient_soft_deleted),
and the DB invariant refuses an active row with a closed episode.

SQLite enforces CHECK constraints, so creating the one table in memory
reproduces the failure exactly: before the fix the flush raises
IntegrityError; after it the closed row is left as history and logged.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.models.clinic import Clinic
from app.models.doctor_patient import DoctorPatient
from app.models.doctor_patient_assignment_event import DoctorPatientAssignmentEvent
from app.models.patient import Patient
from app.models.user import User
from app.seeds.seed_test_users import _ensure_doctor_patient
from tests.fixture_schema import create_tables


@pytest.fixture
def db():
    engine = sa.create_engine("sqlite://")
    # The link table plus the ones the ORM eager-loads with it (patient,
    # doctor, assignment events). SQLite does not enforce the foreign keys
    # without a pragma, so no parent rows are needed; the CHECK constraint on
    # doctor_patient IS enforced.
    create_tables(
        engine,
        [
            Clinic.__table__,
            User.__table__,
            Patient.__table__,
            DoctorPatient.__table__,
            DoctorPatientAssignmentEvent.__table__,
        ],
    )
    with Session(engine) as session:
        yield session


def _closed_link(db: Session) -> DoctorPatient:
    link = DoctorPatient(
        doctor_id=1,
        patient_id=1,
        clinic_id=1,
        role="primary",
        status="completed",
        episode_ended_at=datetime(2026, 9, 1, tzinfo=timezone.utc),
        ended_reason="patient_soft_deleted",
    )
    db.add(link)
    db.commit()
    return link


def test_a_closed_episode_is_left_closed_and_logged(db, caplog):
    link = _closed_link(db)
    with caplog.at_level(logging.INFO, logger="app.seeds.seed_test_users"):
        _ensure_doctor_patient(db, doctor_user_id=1, patient_id=1, clinic_id=1)
        db.commit()
    db.refresh(link)
    assert link.status == "completed"
    assert link.episode_ended_at is not None
    # No second, live assignment was invented either.
    assert db.query(DoctorPatient).count() == 1
    assert any(
        "closed" in record.getMessage() and "patient_soft_deleted" in record.getMessage()
        for record in caplog.records
    ), [record.getMessage() for record in caplog.records]


def test_a_missing_link_is_still_created_active(db):
    _ensure_doctor_patient(db, doctor_user_id=1, patient_id=1, clinic_id=1)
    db.commit()
    link = db.query(DoctorPatient).one()
    assert link.status == "active"
    assert link.episode_ended_at is None


def test_a_paused_link_with_an_open_episode_is_still_reactivated(db):
    db.add(DoctorPatient(doctor_id=1, patient_id=1, clinic_id=1, role="primary", status="paused"))
    db.commit()
    _ensure_doctor_patient(db, doctor_user_id=1, patient_id=1, clinic_id=1)
    db.commit()
    assert db.query(DoctorPatient).one().status == "active"
