"""Assign endpoint auto-enrolls patients without a clinic enrollment."""
from types import SimpleNamespace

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
from tests.conftest_sqlite_helper import create_all_sqlite_safe, drop_all_sqlite_safe


CLINIC_ID = 42
OTHER_CLINIC_ID = 43
DOCTOR_USER_ID = 901
PATIENT_USER_ID = 902

engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def _seed(db):
    db.merge(Clinic(id=CLINIC_ID, name="This Clinic", slug="c1", is_active=True))
    db.merge(Clinic(id=OTHER_CLINIC_ID, name="Other Clinic", slug="c2", is_active=True))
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


def _doctor_user():
    return SimpleNamespace(id=DOCTOR_USER_ID, role="doctor")


def test_assign_creates_enrollment_when_patient_has_none():
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    _seed(db)

    assert db.query(Patient).filter(Patient.user_id == PATIENT_USER_ID).count() == 0

    result = doctor_patient.assign_patient_to_doctor(
        request=doctor_patient.AssignPatientRequest(patient_id=PATIENT_USER_ID),
        current_user=_doctor_user(),
        db=db,
        clinic_id=CLINIC_ID,
    )

    enrollment = db.query(Patient).filter(
        Patient.user_id == PATIENT_USER_ID,
        Patient.clinic_id == CLINIC_ID,
    ).first()
    assignment = db.query(DoctorPatient).filter(
        DoctorPatient.doctor_id == DOCTOR_USER_ID,
        DoctorPatient.patient_id == enrollment.id,
    ).first()
    db.close()
    drop_all_sqlite_safe(engine, Base)

    assert enrollment is not None
    assert enrollment.enrollment_status == "active"
    assert assignment is not None
    assert assignment.status == "active"
    assert result.patient_id == enrollment.id
    assert result.doctor_id == DOCTOR_USER_ID


def test_assign_reactivates_inactive_enrollment():
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    _seed(db)
    stale = Patient(
        user_id=PATIENT_USER_ID,
        clinic_id=CLINIC_ID,
        enrollment_status="discharged",
    )
    db.add(stale)
    db.commit()
    stale_id = stale.id

    doctor_patient.assign_patient_to_doctor(
        request=doctor_patient.AssignPatientRequest(patient_id=PATIENT_USER_ID),
        current_user=_doctor_user(),
        db=db,
        clinic_id=CLINIC_ID,
    )

    db.refresh(stale)
    count = db.query(Patient).filter(
        Patient.user_id == PATIENT_USER_ID,
        Patient.clinic_id == CLINIC_ID,
    ).count()
    status_after = stale.enrollment_status
    db.close()
    drop_all_sqlite_safe(engine, Base)

    assert count == 1, "must reuse the existing clinic enrollment, not create a duplicate"
    assert status_after == "active"
    assert stale_id == stale.id


def test_assign_creates_new_enrollment_when_only_other_clinic_enrollment_exists():
    create_all_sqlite_safe(engine, Base)
    db = TestingSessionLocal()
    _seed(db)
    other = Patient(
        user_id=PATIENT_USER_ID,
        clinic_id=OTHER_CLINIC_ID,
        enrollment_status="active",
        diagnosis="LBP",
    )
    db.add(other)
    db.commit()

    result = doctor_patient.assign_patient_to_doctor(
        request=doctor_patient.AssignPatientRequest(patient_id=other.id),
        current_user=_doctor_user(),
        db=db,
        clinic_id=CLINIC_ID,
    )

    enrollments = db.query(Patient).filter(Patient.user_id == PATIENT_USER_ID).all()
    this_clinic_enrollment = next(e for e in enrollments if e.clinic_id == CLINIC_ID)
    db.close()
    drop_all_sqlite_safe(engine, Base)

    assert len(enrollments) == 2
    assert this_clinic_enrollment.enrollment_status == "active"
    assert this_clinic_enrollment.diagnosis == "LBP"
    assert result.patient_id == this_clinic_enrollment.id
