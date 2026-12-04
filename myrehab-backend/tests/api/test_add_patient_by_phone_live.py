"""Adding a patient by phone must not write to an account another clinic owns.

POST /api/clinic/patients looked the phone up and then, for an existing user:
enrolled it even when it was a doctor or clinic admin, overwrote users.full_name
(one name every clinic sees), and added a second patients row on a repeat add.
The doctor paths add-patient-with-plan and import-referral renamed the same way,
and re-adding a discharged patient flipped it to 'active' without clearing
discharged_at, which ck_patients_active_not_discharged rejects.
"""
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints import clinic_admin, doctor_patient, patients as patients_endpoint
from app.db.database import Base
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.doctor_patient import DoctorPatient
from app.models.patient import Patient
from app.models.user import User
from app.schemas.clinic_admin import ClinicPatientCreate
from app.schemas.patient import CreatePatientRequest
from tests.conftest_sqlite_helper import create_all_sqlite_safe, drop_all_sqlite_safe

CLINIC_A, CLINIC_B = 71, 72
ADMIN_A, DOCTOR_A, DOCTOR_B, PATIENT_B = 710, 711, 720, 721
DOCTOR_B_PHONE = "+998901112233"
PATIENT_B_PHONE = "+998901112244"

engine = create_engine(
    "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
)
Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def _user(id, role, name, phone=None):
    user = User(id=id, role=role, is_active=True, hashed_password="x")
    user.full_name = name
    if phone:
        user.phone = phone
    return user


@pytest.fixture
def db(monkeypatch):
    create_all_sqlite_safe(engine, Base)
    session = Session()
    session.add_all(
        [
            Clinic(id=CLINIC_A, name="A", slug="a71", is_active=True),
            Clinic(id=CLINIC_B, name="B", slug="b72", is_active=True),
            _user(ADMIN_A, "clinic_admin", "Admin A"),
            _user(DOCTOR_A, "doctor", "Doctor A"),
            _user(DOCTOR_B, "doctor", "Ali Valiyev", DOCTOR_B_PHONE),
            _user(PATIENT_B, "patient", "Bemor B", PATIENT_B_PHONE),
        ]
    )
    session.flush()
    session.add_all(
        [
            Doctor(user_id=DOCTOR_A, is_verified=True),
            DoctorClinicMembership(doctor_user_id=DOCTOR_A, clinic_id=CLINIC_A, status="active"),
            DoctorClinicMembership(doctor_user_id=DOCTOR_B, clinic_id=CLINIC_B, status="active"),
            Patient(user_id=PATIENT_B, clinic_id=CLINIC_B, enrollment_status="active"),
        ]
    )
    session.commit()
    sms = MagicMock()
    monkeypatch.setattr(clinic_admin, "enqueue_sms", sms)
    monkeypatch.setattr(doctor_patient, "enqueue_sms", sms)
    monkeypatch.setattr(clinic_admin, "record_admin_action", lambda *a, **k: None)
    session.sms = sms
    yield session
    session.close()
    drop_all_sqlite_safe(engine, Base)


def _admin_adds(db, full_name, phone, **extra):
    return clinic_admin.create_clinic_patient(
        patient_data=ClinicPatientCreate(full_name=full_name, phone=phone, **extra),
        db=db,
        current_user=db.get(User, ADMIN_A),
        clinic_id=CLINIC_A,
    )


def _enrollments(db, user_id, clinic_id=CLINIC_A):
    return db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).all()


def _discharged_in_clinic_a(db, user_id=PATIENT_B):
    db.add(
        Patient(
            user_id=user_id,
            clinic_id=CLINIC_A,
            enrollment_status="discharged",
            discharged_at=datetime.now(timezone.utc),
        )
    )
    db.commit()


# --- POST /api/clinic/patients ------------------------------------------------


def test_clinic_admin_gets_409_for_another_clinics_doctor_and_nothing_changes(db):
    with pytest.raises(HTTPException) as exc:
        _admin_adds(db, "Test Bemor", "+998 90 111 22 33")
    assert exc.value.status_code == 409
    db.rollback()
    assert db.get(User, DOCTOR_B).full_name == "Ali Valiyev"
    assert db.query(Patient).filter(Patient.user_id == DOCTOR_B).count() == 0


def test_clinic_admin_enrolls_another_clinics_patient_without_renaming_them(db):
    _admin_adds(db, "Test Bemor", PATIENT_B_PHONE)
    db.expire_all()
    assert db.get(User, PATIENT_B).full_name == "Bemor B"
    assert len(_enrollments(db, PATIENT_B)) == 1
    assert len(_enrollments(db, PATIENT_B, CLINIC_B)) == 1


def test_clinic_admin_adding_the_same_patient_twice_keeps_one_row(db):
    first = _admin_adds(db, "Bemor B", PATIENT_B_PHONE)
    second = _admin_adds(db, "Bemor B", PATIENT_B_PHONE)
    assert first.id == second.id
    assert len(_enrollments(db, PATIENT_B)) == 1


def test_clinic_admin_re_adding_a_discharged_patient_reactivates_the_row(db):
    _discharged_in_clinic_a(db)
    _admin_adds(db, "Bemor B", PATIENT_B_PHONE)
    [row] = _enrollments(db, PATIENT_B)
    assert (row.enrollment_status, row.discharged_at) == ("active", None)


def test_clinic_admin_re_adding_with_the_same_doctor_keeps_one_live_assignment(db):
    _admin_adds(db, "Bemor B", PATIENT_B_PHONE, doctor_id=DOCTOR_A)
    _admin_adds(db, "Bemor B", PATIENT_B_PHONE, doctor_id=DOCTOR_A)
    [row] = _enrollments(db, PATIENT_B)
    live = db.query(DoctorPatient).filter(
        DoctorPatient.patient_id == row.id,
        DoctorPatient.status == "active",
        DoctorPatient.episode_ended_at.is_(None),
    )
    assert live.count() == 1


def test_clinic_admin_new_phone_creates_user_enrollment_and_setup_link(db):
    result = _admin_adds(db, "Yangi Bemor", "+998905556677")
    user = db.get(User, result.user_id)
    assert (user.role, user.full_name) == ("patient", "Yangi Bemor")
    assert len(_enrollments(db, user.id)) == 1
    assert db.sms.call_args.kwargs["template_name"] == "account_setup_link"


# --- doctor paths that look the phone up the same way ---------------------------


def _doctor_adds_with_plan(db, name, phone):
    return doctor_patient.add_patient_with_plan(
        request={"patient_name": name, "patient_phone": phone},
        current_user=db.get(User, DOCTOR_A),
        db=db,
        clinic_id=CLINIC_A,
    )


def _doctor_imports_referral(db, name, phone):
    return doctor_patient.import_referral_patient(
        payload=doctor_patient.ImportReferralRequest(full_name=name, phone=phone),
        current_user=db.get(User, DOCTOR_A),
        db=db,
        clinic_id=CLINIC_A,
    )


def test_add_patient_with_plan_gets_409_for_another_clinics_doctor(db):
    with pytest.raises(HTTPException) as exc:
        _doctor_adds_with_plan(db, "Test Bemor", DOCTOR_B_PHONE)
    assert exc.value.status_code == 409
    db.rollback()
    assert db.get(User, DOCTOR_B).full_name == "Ali Valiyev"
    assert db.query(Patient).filter(Patient.user_id == DOCTOR_B).count() == 0


def test_add_patient_with_plan_does_not_rename_another_clinics_patient(db):
    _doctor_adds_with_plan(db, "Test Bemor", PATIENT_B_PHONE)
    db.expire_all()
    assert db.get(User, PATIENT_B).full_name == "Bemor B"


def test_import_referral_does_not_rename_another_clinics_patient(db):
    _doctor_imports_referral(db, "Test Bemor", PATIENT_B_PHONE)
    db.expire_all()
    assert db.get(User, PATIENT_B).full_name == "Bemor B"


def test_import_referral_re_adding_a_discharged_patient_reactivates_the_row(db):
    _discharged_in_clinic_a(db)
    _doctor_imports_referral(db, "Bemor B", PATIENT_B_PHONE)
    [row] = _enrollments(db, PATIENT_B)
    assert (row.enrollment_status, row.discharged_at) == ("active", None)


def test_doctor_create_patient_re_adding_a_discharged_patient_reactivates_the_row(db):
    _discharged_in_clinic_a(db)
    patients_endpoint.create_patient(
        payload=CreatePatientRequest(full_name="Bemor B", phone=PATIENT_B_PHONE),
        current_user=db.get(User, DOCTOR_A),
        db=db,
        clinic_id=CLINIC_A,
    )
    [row] = _enrollments(db, PATIENT_B)
    assert (row.enrollment_status, row.discharged_at) == ("active", None)
