"""Regression: an assignment whose episode has ended must not be treated as a
LIVE assignment by the status-only checks.

Bug (reproduced live on production): a DoctorPatient row with status='active'
but episode_ended_at set — produced by legacy/migration data, or historically by
any path that ends an episode without flipping status — was:
  * hidden by GET /doctor-patient/my (which requires episode_ended_at IS NULL),
  * yet counted as an active assignment by POST /assign's duplicate check and by
    verify_doctor_owns_patient (which checked status alone).
So the patient was invisible in the list but could neither be re-assigned
("already assigned", 400) nor was ownership correctly withdrawn. The fix makes
"active assignment" mean status='active' AND episode_ended_at IS NULL everywhere.
"""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints import doctor_patient
from app.db.database import Base
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.doctor_patient import DoctorPatient
from app.models.patient import Patient
from app.models.user import User
from tests.conftest_sqlite_helper import (
    create_all_sqlite_safe,
    drop_all_sqlite_safe,
    relax_check_constraints,
)


CLINIC_ID = 42
DOCTOR_USER_ID = 901
PATIENT_USER_ID = 902

engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
relax_check_constraints(engine)  # these tests seed legacy pre-constraint data
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def _seed_stuck_state(db):
    """Doctor + patient with an ACTIVE enrollment and an assignment that is
    status='active' but has a set episode_ended_at (the inconsistent row)."""
    db.merge(Clinic(id=CLINIC_ID, name="Clinic", slug="c1", is_active=True))
    db.merge(User(id=DOCTOR_USER_ID, role="doctor", is_active=True, hashed_password="x"))
    db.merge(Doctor(user_id=DOCTOR_USER_ID, is_verified=True))
    db.merge(
        DoctorClinicMembership(
            doctor_user_id=DOCTOR_USER_ID,
            clinic_id=CLINIC_ID,
            status="active",
            is_primary_membership=True,
        )
    )
    db.merge(User(id=PATIENT_USER_ID, role="patient", is_active=True, hashed_password="x"))
    db.commit()
    enrollment = Patient(
        user_id=PATIENT_USER_ID, clinic_id=CLINIC_ID, enrollment_status="active"
    )
    db.add(enrollment)
    db.commit()
    db.add(
        DoctorPatient(
            doctor_id=DOCTOR_USER_ID,
            patient_id=enrollment.id,
            clinic_id=CLINIC_ID,
            status="active",  # left active...
            role="specialist",
            episode_ended_at=datetime.now(timezone.utc),  # ...but episode ended
        )
    )
    db.commit()
    return enrollment


def _doctor_user():
    return SimpleNamespace(id=DOCTOR_USER_ID, role="doctor")


def test_my_patients_hides_an_ended_episode():
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    _seed_stuck_state(db)
    result = doctor_patient.get_my_patients(
        current_user=_doctor_user(), skip=0, limit=50, db=db, clinic_id=CLINIC_ID
    )
    db.close()
    drop_all_sqlite_safe(engine, Base)
    assert result == []  # already correct; the list is the source of truth


def test_verify_ownership_denies_an_ended_episode():
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    enrollment = _seed_stuck_state(db)
    with pytest.raises(HTTPException) as exc:
        doctor_patient.verify_doctor_owns_patient(
            db, DOCTOR_USER_ID, enrollment.id, CLINIC_ID
        )
    db.close()
    drop_all_sqlite_safe(engine, Base)
    assert exc.value.status_code == 403  # ownership withdrawn, consistent with /my


def test_can_reassign_after_episode_ended():
    """The core stuck-state fix: an ended-episode row must not block a new
    assignment, and the re-assigned patient becomes visible in /my."""
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    enrollment = _seed_stuck_state(db)

    # Before the fix this raised HTTPException(400, "already assigned").
    result = doctor_patient.assign_patient_to_doctor(
        request=doctor_patient.AssignPatientRequest(
            patient_id=enrollment.id, role="primary"
        ),
        current_user=_doctor_user(),
        db=db,
        clinic_id=CLINIC_ID,
    )
    assert result.patient_id == enrollment.id

    # A fresh LIVE assignment now exists, and /my shows the patient.
    live = (
        db.query(DoctorPatient)
        .filter(
            DoctorPatient.doctor_id == DOCTOR_USER_ID,
            DoctorPatient.patient_id == enrollment.id,
            DoctorPatient.status == "active",
            DoctorPatient.episode_ended_at.is_(None),
        )
        .count()
    )
    listed = doctor_patient.get_my_patients(
        current_user=_doctor_user(), skip=0, limit=50, db=db, clinic_id=CLINIC_ID
    )
    db.close()
    drop_all_sqlite_safe(engine, Base)
    assert live == 1
    assert [p.patient_id for p in listed] == [enrollment.id]


def test_unassign_targets_the_live_assignment_not_a_closed_one():
    """assign -> unassign -> re-assign -> unassign must leave /my empty. The
    unassign query must close the LIVE row, not an older already-closed one."""
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    enrollment = _seed_stuck_state(db)  # one closed (ended) row already present

    # Re-assign: creates a fresh LIVE row alongside the older closed one.
    doctor_patient.assign_patient_to_doctor(
        request=doctor_patient.AssignPatientRequest(patient_id=enrollment.id),
        current_user=_doctor_user(),
        db=db,
        clinic_id=CLINIC_ID,
    )
    assert len(
        doctor_patient.get_my_patients(
            current_user=_doctor_user(), skip=0, limit=50, db=db, clinic_id=CLINIC_ID
        )
    ) == 1

    with patch.object(doctor_patient, "get_patient_or_404", return_value=enrollment):
        doctor_patient.unassign_patient(
            patient_id=enrollment.id,
            current_user=_doctor_user(),
            db=db,
            clinic_id=CLINIC_ID,
        )

    listed = doctor_patient.get_my_patients(
        current_user=_doctor_user(), skip=0, limit=50, db=db, clinic_id=CLINIC_ID
    )
    # No LIVE assignment remains.
    remaining_live = (
        db.query(DoctorPatient)
        .filter(
            DoctorPatient.patient_id == enrollment.id,
            DoctorPatient.status == "active",
            DoctorPatient.episode_ended_at.is_(None),
        )
        .count()
    )
    db.close()
    drop_all_sqlite_safe(engine, Base)
    assert listed == []
    assert remaining_live == 0
