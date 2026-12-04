"""Regression: clinic-admin unassign must close the LIVE assignment, not an
older already-ended one that was left status='active'.

Same root class as the doctor-patient fixes: "active assignment" means
status='active' AND episode_ended_at IS NULL. Without the episode_ended_at guard,
.first() could pick a lower-id ended-episode row and "unassign" that closed row
while the real live assignment keeps the patient shown as assigned.
"""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints import clinic_admin
from app.db.database import Base
from app.models.clinic import Clinic
from app.models.doctor_patient import DoctorPatient
from app.models.patient import Patient
from app.models.user import User
from app.schemas.clinic_admin import PatientUnassignRequest
from tests.conftest_sqlite_helper import (
    create_all_sqlite_safe,
    drop_all_sqlite_safe,
    relax_check_constraints,
)


CLINIC_ID = 61
ADMIN_ID = 610
DOCTOR_ID = 611
PATIENT_USER_ID = 612

engine = create_engine(
    "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
)
relax_check_constraints(engine)  # this test seeds legacy pre-constraint data
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def test_clinic_admin_unassign_targets_the_live_assignment():
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    db.merge(Clinic(id=CLINIC_ID, name="C", slug="c61", is_active=True))
    db.merge(User(id=ADMIN_ID, role="clinic_admin", is_active=True, hashed_password="x"))
    db.merge(User(id=DOCTOR_ID, role="doctor", is_active=True, hashed_password="x"))
    db.merge(User(id=PATIENT_USER_ID, role="patient", is_active=True, hashed_password="x"))
    db.commit()
    enrollment = Patient(
        user_id=PATIENT_USER_ID, clinic_id=CLINIC_ID, enrollment_status="active"
    )
    db.add(enrollment)
    db.commit()
    # Older row left status='active' but with a set episode_ended_at (added first
    # so it has the lower id that an unfiltered .first() would pick)...
    db.add(
        DoctorPatient(
            doctor_id=DOCTOR_ID,
            patient_id=enrollment.id,
            clinic_id=CLINIC_ID,
            status="active",
            role="specialist",
            episode_ended_at=datetime.now(timezone.utc),
        )
    )
    db.commit()
    # ...and the real LIVE assignment.
    live = DoctorPatient(
        doctor_id=DOCTOR_ID,
        patient_id=enrollment.id,
        clinic_id=CLINIC_ID,
        status="active",
        role="primary",
        episode_ended_at=None,
    )
    db.add(live)
    db.commit()
    live_id = live.id

    admin = SimpleNamespace(id=ADMIN_ID, role="clinic_admin")
    with patch.object(
        clinic_admin, "_resolve_active_patient_in_clinic", return_value=enrollment
    ), patch.object(clinic_admin, "record_admin_action", lambda *a, **k: None):
        result = clinic_admin.unassign_patient_from_doctor(
            patient_id=enrollment.id,
            unassign_data=PatientUnassignRequest(reason="test"),
            db=db,
            current_user=admin,
            clinic_id=CLINIC_ID,
        )

    remaining_live = (
        db.query(DoctorPatient)
        .filter(
            DoctorPatient.patient_id == enrollment.id,
            DoctorPatient.status == "active",
            DoctorPatient.episode_ended_at.is_(None),
        )
        .count()
    )
    closed = db.query(DoctorPatient).filter(DoctorPatient.id == live_id).first()
    db.close()
    drop_all_sqlite_safe(engine, Base)

    assert result.success
    assert remaining_live == 0  # the LIVE row was the one closed
    assert closed.status == "completed"
