"""Clinic-admin governance over doctors: verification, specialty, assignment.

Real in-memory SQLite and the endpoint functions themselves, so each test
fails if the production rule it names is removed:

  * a patient is never handed to an unverified doctor;
  * creating a doctor account does not verify it;
  * specialty has one governed write path (canonical vocabulary + audit), and its
    authority is the system admin, never a clinic admin (user requirement ADD-SPEC-010,
    2026-09-17): a clinic admin may propose a specialty when creating a doctor, and
    approving the doctor lets the system confirm it automatically;
  * a clinic admin governs only doctors attached to their own clinic, and an
    invitation the doctor has not accepted does not hand them over;
  * a new doctor account gets a one-time password that never reaches logs
    or SMS; an existing account, or one another clinic has, keeps its own.
"""

import json
import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import JSON, Column, MetaData, Table, create_engine
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints import admin, auth, clinic_admin, eb_feed
from app.core.exception_handler import AppException
from app.core.security import verify_password
from app.models.audit_log import AuditLog
from app.models.clinic import Clinic
from app.models.doctor import Doctor, DoctorSpecialtyAudit
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.doctor_patient import DoctorPatient
from app.models.doctor_patient_assignment_event import DoctorPatientAssignmentEvent
from app.models.doctor_review import DoctorReview
from app.models.eb_notification import DoctorEBPreferences
from app.models.password_setup_token import PasswordSetupToken
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.rehab_plan import RehabPlan
from app.models.user import User
from app.models.user_session import UserSession
from app.schemas.clinic_admin import (
    ClinicDoctorCreate,
    ClinicDoctorUpdate,
    ClinicPatientCreate,
    DoctorSpecialtyAssignRequest,
    DoctorSpecialtyReviewRequest,
    DoctorVerificationRequest,
    JoinRequestApprovalRequest,
    PatientAssignRequest,
)
from app.services.doctor_specialty import pending_specialty_change
from tests.fixture_schema import create_tables, drop_tables

engine = create_engine(
    "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

TABLES = [
    Clinic.__table__,
    User.__table__,
    Doctor.__table__,
    DoctorReview.__table__,
    DoctorSpecialtyAudit.__table__,
    DoctorClinicMembership.__table__,
    Patient.__table__,
    PatientEnrollmentEvent.__table__,
    DoctorPatient.__table__,
    DoctorPatientAssignmentEvent.__table__,
    PasswordSetupToken.__table__,
    RehabPlan.__table__,
    UserSession.__table__,
    AuditLog.__table__,
]

# doctor_eb_preferences has PostgreSQL ARRAY columns, which SQLite cannot
# create. A JSON-typed copy of the table plus a list adapter lets the
# specialty mirror run here; the ORM still maps the real model onto it.
_prefs = DoctorEBPreferences.__table__
EB_PREFERENCES_SQLITE = Table(
    _prefs.name,
    MetaData(),
    *(
        Column(c.name, JSON() if isinstance(c.type, ARRAY) else c.type, primary_key=c.primary_key)
        for c in _prefs.columns
    ),
)


@pytest.fixture
def db():
    sqlite3.register_adapter(list, json.dumps)
    create_tables(engine, [*TABLES, EB_PREFERENCES_SQLITE])
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        drop_tables(engine, [*TABLES, EB_PREFERENCES_SQLITE])
        sqlite3.adapters.pop((list, sqlite3.PrepareProtocol), None)


@pytest.fixture(autouse=True)
def _no_sms(monkeypatch):
    monkeypatch.setattr(clinic_admin, "enqueue_sms", lambda *a, **kw: None)


def _add(db, obj):
    db.add(obj)
    db.commit()
    db.refresh(obj)
    return obj


def _clinic(db, slug="clinic-a"):
    return _add(
        db,
        Clinic(name=slug, slug=slug, city="Tashkent", is_active=True, max_patients=500, max_doctors=50),
    )


def _clinic_admin(db):
    return _add(db, User(role="clinic_admin", is_active=True, full_name="Admin"))


def _system_admin(db):
    return _add(db, User(role="admin", is_active=True, full_name="System admin"))


def _doctor(db, clinic_id, *, verified, membership="active", specialty="unspecified",
            specialty_status="unconfirmed", initiated_by="admin"):
    user = _add(db, User(role="doctor", is_active=True, full_name="Dr. Test",
                         phone="+998900000000"))
    _add(db, Doctor(user_id=user.id, is_verified=verified, specialty=specialty,
                    specialty_status=specialty_status))
    _add(db, DoctorClinicMembership(doctor_user_id=user.id, clinic_id=clinic_id,
                                    status=membership, initiated_by=initiated_by))
    return user


def _patient(db, clinic_id):
    user = _add(db, User(role="patient", is_active=True, full_name="Patient"))
    return _add(db, Patient(clinic_id=clinic_id, user_id=user.id, enrollment_status="active"))


def _profile(db, user_id):
    return db.query(Doctor).filter(Doctor.user_id == user_id).one()


# ─── Assignment requires a verified doctor ─────────────────────────────────


def test_assign_rejects_unverified_doctor(db):
    clinic = _clinic(db)
    doctor = _doctor(db, clinic.id, verified=False)
    patient = _patient(db, clinic.id)

    with pytest.raises(AppException) as exc:
        clinic_admin.assign_patient_to_doctor(
            patient_id=patient.id,
            assign_data=PatientAssignRequest(doctor_id=doctor.id),
            db=db,
            current_user=_clinic_admin(db),
            clinic_id=clinic.id,
        )

    assert exc.value.status_code == 422
    assert exc.value.code == "CANNOT_ASSIGN_UNVERIFIED"
    assert db.query(DoctorPatient).count() == 0


def test_assign_to_verified_doctor_creates_assignment(db):
    clinic = _clinic(db)
    doctor = _doctor(db, clinic.id, verified=True)
    patient = _patient(db, clinic.id)

    result = clinic_admin.assign_patient_to_doctor(
        patient_id=patient.id,
        assign_data=PatientAssignRequest(doctor_id=doctor.id),
        db=db,
        current_user=_clinic_admin(db),
        clinic_id=clinic.id,
    )

    assert result.success is True
    assert db.query(DoctorPatient).filter(DoctorPatient.doctor_id == doctor.id).count() == 1


def test_create_patient_with_unverified_doctor_is_rejected(db):
    clinic = _clinic(db)
    doctor = _doctor(db, clinic.id, verified=False)
    admin_user = _clinic_admin(db)

    with pytest.raises(AppException) as exc:
        clinic_admin.create_clinic_patient(
            patient_data=ClinicPatientCreate(full_name="New Patient", doctor_id=doctor.id),
            db=db,
            current_user=admin_user,
            clinic_id=clinic.id,
        )
    db.rollback()

    assert exc.value.code == "CANNOT_ASSIGN_UNVERIFIED"
    assert db.query(Patient).count() == 0


# ─── Creating a doctor account does not verify it ──────────────────────────


def test_new_doctor_starts_unverified(db):
    clinic = _clinic(db)

    result = clinic_admin.create_clinic_doctor(
        doctor_data=ClinicDoctorCreate(full_name="Dr. New", phone="+998901112233"),
        db=db,
        current_user=_clinic_admin(db),
        clinic_id=clinic.id,
    )

    profile = _profile(db, result.user_id)
    assert result.is_verified is False
    assert profile.is_verified is False
    assert profile.verified_at is None
    assert profile.verified_by_user_id is None


def test_create_doctor_rejects_unknown_specialty(db):
    clinic = _clinic(db)

    with pytest.raises(AppException) as exc:
        clinic_admin.create_clinic_doctor(
            doctor_data=ClinicDoctorCreate(full_name="Dr. New", phone="+998901112233",
                                           specialty="ortaped"),
            db=db,
            current_user=_clinic_admin(db),
            clinic_id=clinic.id,
        )
    db.rollback()

    assert exc.value.status_code == 422
    assert exc.value.code == "UNKNOWN_SPECIALTY"
    assert "orthopedics" in exc.value.details[0]["allowed"]
    assert db.query(User).filter(User.role == "doctor").count() == 0


def test_create_doctor_stores_a_clinic_admins_specialty_as_pending(db):
    # Was "..._as_confirmed" with reason assigned_by_clinic_admin. ADD-SPEC-010: a clinic
    # admin only proposes; the system-admin policy confirms once the doctor is approved.
    clinic = _clinic(db)
    admin_user = _clinic_admin(db)

    result = clinic_admin.create_clinic_doctor(
        doctor_data=ClinicDoctorCreate(full_name="Dr. New", phone="+998901112233",
                                       specialty="Orthopedics"),
        db=db,
        current_user=admin_user,
        clinic_id=clinic.id,
    )

    profile = _profile(db, result.user_id)
    assert profile.specialty == "orthopedics"
    assert profile.specialty_status == "pending"
    assert profile.specialty_confirmed_at is None
    audit = db.query(DoctorSpecialtyAudit).one()
    assert audit.changed_by_user_id == admin_user.id
    assert (audit.reason, audit.resulting_status) == ("proposed_by_clinic_admin", "pending")


# ─── One governed write path for specialty ─────────────────────────────────


def test_a_clinic_admin_cannot_set_a_specialty(db):
    clinic = _clinic(db)
    doctor = _doctor(db, clinic.id, verified=True)

    with pytest.raises(AppException) as exc:
        clinic_admin.set_clinic_doctor_specialty(
            doctor_user_id=doctor.id,
            payload=DoctorSpecialtyAssignRequest(specialty="orthopedics"),
            db=db,
            current_user=_clinic_admin(db),
            clinic_id=clinic.id,
        )

    assert (exc.value.status_code, exc.value.code) == (403, "SPECIALTY_CONFIRMED_BY_SYSTEM_ADMIN")
    assert _profile(db, doctor.id).specialty == "unspecified"
    assert db.query(DoctorSpecialtyAudit).count() == 0


def test_put_specialty_confirms_and_audits(db):
    # The same governed write path, now owned by the system admin (ADD-SPEC-010).
    clinic = _clinic(db)
    doctor = _doctor(db, clinic.id, verified=True)
    admin_user = _system_admin(db)

    result = admin.assign_doctor_specialty(
        doctor_user_id=doctor.id,
        payload=DoctorSpecialtyAssignRequest(specialty="orthopedics",
                                             subspecialties=["sports_medicine"]),
        current_user=admin_user,
        db=db,
    )

    assert result.specialty == "orthopedics"
    assert result.subspecialties == ["sports_medicine"]
    assert result.specialty_status == "verified"
    assert result.specialty_version == 2
    assert result.specialty_confirmed_at is not None
    audit = db.query(DoctorSpecialtyAudit).one()
    assert (audit.previous_specialty, audit.requested_specialty) == ("unspecified", "orthopedics")
    assert audit.changed_by_user_id == admin_user.id
    assert audit.reason == "assigned_by_system_admin"
    prefs = db.query(DoctorEBPreferences).one()
    assert prefs.specialty == "orthopedics"


def test_put_specialty_rejects_unknown_with_allowed_list(db):
    clinic = _clinic(db)
    doctor = _doctor(db, clinic.id, verified=True)

    with pytest.raises(AppException) as exc:
        admin.assign_doctor_specialty(
            doctor_user_id=doctor.id,
            payload=DoctorSpecialtyAssignRequest(specialty="ortaped"),
            current_user=_system_admin(db),
            db=db,
        )

    assert exc.value.code == "UNKNOWN_SPECIALTY"
    assert "oncology" in exc.value.details[0]["allowed"]
    assert _profile(db, doctor.id).specialty == "unspecified"


def test_put_specialty_rejects_doctor_from_another_clinic(db):
    own = _clinic(db, "clinic-a")
    other = _clinic(db, "clinic-b")
    doctor = _doctor(db, other.id, verified=True)

    # Was 404 (another clinic's doctor). A clinic admin now has no specialty write at all, so
    # the refusal is the authority rule, before any clinic lookup could reveal the doctor.
    with pytest.raises(HTTPException) as exc:
        clinic_admin.set_clinic_doctor_specialty(
            doctor_user_id=doctor.id,
            payload=DoctorSpecialtyAssignRequest(specialty="orthopedics"),
            db=db,
            current_user=_clinic_admin(db),
            clinic_id=own.id,
        )

    assert exc.value.status_code == 403
    assert _profile(db, doctor.id).specialty == "unspecified"


def test_patch_doctor_rejects_specialty_field():
    with pytest.raises(ValidationError):
        ClinicDoctorUpdate(specialty="orthopedics")


# ─── Verification confirms the declared specialty ──────────────────────────


def test_clinic_approval_lets_the_system_confirm_the_declared_specialty(db):
    # The clinic approves the doctor; the confirmation itself is the system-admin policy's
    # (ADD-SPEC-010), recorded as the doctor's own choice confirmed automatically, no
    # longer "confirmed_at_verification" by the clinic admin.
    clinic = _clinic(db)
    doctor = _doctor(db, clinic.id, verified=False, specialty="orthopedics",
                     specialty_status="pending")

    clinic_admin.verify_doctor_in_clinic(
        doctor_user_id=doctor.id,
        request=DoctorVerificationRequest(approve=True, license_number="TEST-1"),
        db=db,
        current_user=_clinic_admin(db),
        clinic_id=clinic.id,
    )

    profile = _profile(db, doctor.id)
    assert profile.specialty_status == "verified"
    assert profile.specialty_confirmed_at is not None
    audit = db.query(DoctorSpecialtyAudit).one()
    assert (audit.reason, audit.changed_by_user_id) == (
        "auto_confirmed_by_system_admin_policy",
        doctor.id,
    )


@pytest.mark.parametrize("missing", ["membership", "clinic"])
def test_approval_alone_does_not_confirm_without_an_active_membership_in_an_active_clinic(
    db, missing
):
    clinic = _clinic(db)
    doctor = _doctor(db, clinic.id, verified=False, specialty="orthopedics",
                     specialty_status="pending",
                     membership="invited" if missing == "membership" else "active")
    if missing == "clinic":
        clinic.is_active = False
        db.commit()

    admin.verify_doctor(
        request=admin.DoctorVerificationRequest(
            doctor_user_id=doctor.id, approve=True, license_number="TEST-1"
        ),
        current_user=_system_admin(db),
        db=db,
    )

    assert _profile(db, doctor.id).specialty_status == "pending"


def test_admin_verify_confirms_declared_specialty(db):
    clinic = _clinic(db)
    doctor = _doctor(db, clinic.id, verified=False, specialty="oncology",
                     specialty_status="pending")
    system_admin = _add(db, User(role="admin", is_active=True))

    admin.verify_doctor(
        request=admin.DoctorVerificationRequest(
            doctor_user_id=doctor.id, approve=True, license_number="TEST-1"
        ),
        current_user=system_admin,
        db=db,
    )

    assert _profile(db, doctor.id).specialty_status == "verified"


# ─── Verification records the evidence it was based on ─────────────────────


def test_rejection_requires_a_note():
    with pytest.raises(ValidationError):
        DoctorVerificationRequest(approve=False)


def test_approval_requires_a_license_number():
    with pytest.raises(ValidationError):
        DoctorVerificationRequest(approve=True)


def test_approval_refuses_an_expired_license():
    with pytest.raises(ValidationError):
        DoctorVerificationRequest(approve=True, license_number="TEST-1", license_expires_at="2020-01-01")


def test_rejection_can_record_the_expired_license_it_rests_on():
    request = DoctorVerificationRequest(approve=False, note="License expired",
                                        license_expires_at="2020-01-01")
    assert str(request.license_expires_at) == "2020-01-01"


def test_verification_stores_the_license(db):
    clinic = _clinic(db)
    doctor = _doctor(db, clinic.id, verified=False)

    clinic_admin.verify_doctor_in_clinic(
        doctor_user_id=doctor.id,
        request=DoctorVerificationRequest(approve=True, license_number="DOC-2021-004512",
                                          license_expires_at="2031-06-01", note="Diplom asl nusxada"),
        db=db, current_user=_clinic_admin(db), clinic_id=clinic.id,
    )

    profile = _profile(db, doctor.id)
    assert profile.license_number == "DOC-2021-004512"
    assert str(profile.license_expires_at) == "2031-06-01"
    assert profile.verification_note == "Diplom asl nusxada"


def test_join_request_approval_does_not_verify(db):
    clinic = _clinic(db)
    doctor = _doctor(db, clinic.id, verified=False, membership="invited",
                     initiated_by="doctor", specialty="neurology", specialty_status="pending")
    membership = db.query(DoctorClinicMembership).filter_by(doctor_user_id=doctor.id).one()

    result = clinic_admin.approve_join_request(
        membership_id=membership.id,
        request=JoinRequestApprovalRequest(),
        db=db,
        current_user=_clinic_admin(db),
        clinic_id=clinic.id,
    )

    profile = _profile(db, doctor.id)
    assert result.status == "active"
    assert profile.is_verified is False
    assert profile.specialty_status == "pending"


# ─── A clinic admin governs only their own clinic's doctors ────────────────


def test_clinic_verify_rejects_doctor_outside_clinic(db):
    own = _clinic(db, "clinic-a")
    other = _clinic(db, "clinic-b")
    doctor = _doctor(db, other.id, verified=False)

    with pytest.raises(HTTPException) as exc:
        clinic_admin.verify_doctor_in_clinic(
            doctor_user_id=doctor.id,
            request=DoctorVerificationRequest(approve=True, license_number="TEST-1"),
            db=db,
            current_user=_clinic_admin(db),
            clinic_id=own.id,
        )

    assert exc.value.status_code == 404
    assert _profile(db, doctor.id).is_verified is False


# ─── An invitation the doctor has not accepted does not hand them over ─────


def _established_doctor(db, phone, *, hashed_password="real"):
    user = _add(db, User(role="doctor", is_active=True, full_name="Dr. X", hashed_password=hashed_password))
    user.phone = phone
    db.commit()
    _add(db, Doctor(user_id=user.id, is_verified=True))
    return user


def _invite(db, admin_user, clinic_id, phone):
    return clinic_admin.create_clinic_doctor(
        doctor_data=ClinicDoctorCreate(full_name="Dr. X", phone=phone),
        db=db, current_user=admin_user, clinic_id=clinic_id,
    )


def test_an_unaccepted_invitation_does_not_let_a_clinic_admin_reset_an_established_account(db):
    clinic_a, clinic_b = _clinic(db, "clinic-a"), _clinic(db, "clinic-b")
    doctor = _established_doctor(db, "+998903332211")
    # Invited by clinic A, not yet accepted: no ACTIVE membership anywhere.
    _add(db, DoctorClinicMembership(doctor_user_id=doctor.id, clinic_id=clinic_a.id, status="invited"))
    now = datetime.now(timezone.utc)
    _add(db, UserSession(user_id=doctor.id, token_hash="h", is_active=True, created_at=now,
                         last_seen_at=now, expires_at=now + timedelta(days=1)))
    admin_b = _clinic_admin(db)
    _invite(db, admin_b, clinic_b.id, "+998903332211")

    with pytest.raises(AppException) as exc:
        clinic_admin.reset_clinic_doctor_password(
            doctor_user_id=doctor.id, db=db, current_user=admin_b, clinic_id=clinic_b.id,
        )
    db.rollback()

    assert exc.value.status_code == 403
    assert exc.value.code == "DOCTOR_INVITATION_NOT_ACCEPTED"
    assert db.get(User, doctor.id).hashed_password == "real"
    assert db.query(UserSession).filter(UserSession.is_active.is_(True)).count() == 1


def test_an_invitation_does_not_hand_over_a_first_login_doctor_another_clinic_created(db):
    clinic_a, clinic_b = _clinic(db, "clinic-a"), _clinic(db, "clinic-b")
    created = _invite(db, _clinic_admin(db), clinic_a.id, "+998901112233")
    admin_b = _clinic_admin(db)
    _invite(db, admin_b, clinic_b.id, "+998901112233")

    with pytest.raises(AppException) as exc:
        clinic_admin.reset_clinic_doctor_password(
            doctor_user_id=created.user_id, db=db, current_user=admin_b, clinic_id=clinic_b.id,
        )
    db.rollback()

    assert exc.value.code == "DOCTOR_INVITATION_NOT_ACCEPTED"
    assert verify_password(created.temporary_password, db.get(User, created.user_id).hashed_password)


def test_an_invitation_does_not_put_another_clinics_doctor_under_this_clinic_admin(db):
    clinic_a, clinic_b = _clinic(db, "clinic-a"), _clinic(db, "clinic-b")
    doctor = _established_doctor(db, "+998904443322")
    _add(db, DoctorClinicMembership(doctor_user_id=doctor.id, clinic_id=clinic_a.id, status="active"))
    _pending_change(db, doctor.id)
    admin_b = _clinic_admin(db)
    _invite(db, admin_b, clinic_b.id, "+998904443322")

    refusals = []
    for write in (
        lambda: clinic_admin.verify_doctor_in_clinic(
            doctor_user_id=doctor.id, request=DoctorVerificationRequest(approve=False, note="no"),
            db=db, current_user=admin_b, clinic_id=clinic_b.id,
        ),
        lambda: clinic_admin.set_clinic_doctor_specialty(
            doctor_user_id=doctor.id, payload=DoctorSpecialtyAssignRequest(specialty="oncology"),
            db=db, current_user=admin_b, clinic_id=clinic_b.id,
        ),
        lambda: clinic_admin.review_clinic_doctor_specialty(
            doctor_user_id=doctor.id, payload=DoctorSpecialtyReviewRequest(approve=True),
            db=db, current_user=admin_b, clinic_id=clinic_b.id,
        ),
    ):
        with pytest.raises(AppException) as exc:
            write()
        db.rollback()
        refusals.append((exc.value.status_code, exc.value.code))

    # Specialty writes are refused by authority first (ADD-SPEC-010); verification by the
    # unaccepted invitation, as before.
    assert refusals == [
        (403, "DOCTOR_INVITATION_NOT_ACCEPTED"),
        (403, "SPECIALTY_CONFIRMED_BY_SYSTEM_ADMIN"),
        (403, "SPECIALTY_CONFIRMED_BY_SYSTEM_ADMIN"),
    ]
    profile = _profile(db, doctor.id)
    assert profile.is_verified is True
    assert profile.specialty == "unspecified"
    assert pending_specialty_change(db, profile) is not None


def test_a_doctor_another_clinic_reset_and_removed_is_not_this_clinics_to_claim(db):
    clinic_a, clinic_b = _clinic(db, "clinic-a"), _clinic(db, "clinic-b")
    doctor = _established_doctor(db, "+998903332299")
    _add(db, DoctorClinicMembership(doctor_user_id=doctor.id, clinic_id=clinic_a.id, status="active"))
    admin_a = _clinic_admin(db)
    # Offboarding at A: lock the account out, then remove the doctor. The reset
    # leaves must_change_password set, which looks like a first login.
    offboarding = clinic_admin.reset_clinic_doctor_password(
        doctor_user_id=doctor.id, db=db, current_user=admin_a, clinic_id=clinic_a.id,
    )
    clinic_admin.remove_clinic_doctor_membership(
        doctor_user_id=doctor.id, db=db, current_user=admin_a, clinic_id=clinic_a.id,
    )
    admin_b = _clinic_admin(db)
    _invite(db, admin_b, clinic_b.id, "+998903332299")

    with pytest.raises(AppException) as exc:
        clinic_admin.reset_clinic_doctor_password(
            doctor_user_id=doctor.id, db=db, current_user=admin_b, clinic_id=clinic_b.id,
        )
    db.rollback()

    assert exc.value.code == "DOCTOR_INVITATION_NOT_ACCEPTED"
    assert verify_password(offboarding.temporary_password, db.get(User, doctor.id).hashed_password)


def test_a_doctors_own_join_request_is_refused_as_not_yet_approved(db):
    clinic = _clinic(db)
    doctor = _doctor(db, clinic.id, verified=False, membership="invited", initiated_by="doctor")

    with pytest.raises(AppException) as exc:
        clinic_admin.verify_doctor_in_clinic(
            doctor_user_id=doctor.id, request=DoctorVerificationRequest(approve=True, license_number="TEST-1"),
            db=db, current_user=_clinic_admin(db), clinic_id=clinic.id,
        )
    db.rollback()

    assert (exc.value.status_code, exc.value.code) == (403, "DOCTOR_JOIN_REQUEST_NOT_APPROVED")
    assert _profile(db, doctor.id).is_verified is False


def test_a_doctor_this_clinic_created_stays_governable_until_they_accept(db):
    clinic = _clinic(db)
    admin_user = _clinic_admin(db)
    created = _invite(db, admin_user, clinic.id, "+998901112233")
    user = db.get(User, created.user_id)
    user.temp_password_expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
    db.commit()

    # The specialty step was a clinic-admin write; that authority is the system admin's now
    # (ADD-SPEC-010), so governability is shown by verification and the password reset.
    clinic_admin.verify_doctor_in_clinic(
        doctor_user_id=user.id, request=DoctorVerificationRequest(approve=True, license_number="TEST-1"),
        db=db, current_user=admin_user, clinic_id=clinic.id,
    )
    result = clinic_admin.reset_clinic_doctor_password(
        doctor_user_id=user.id, db=db, current_user=admin_user, clinic_id=clinic.id,
    )

    profile = _profile(db, user.id)
    assert profile.is_verified is True
    assert verify_password(result.temporary_password, db.get(User, user.id).hashed_password)


def test_a_never_activated_doctor_invited_only_here_stays_governable(db):
    clinic = _clinic(db)
    doctor = _established_doctor(db, "+998905556677", hashed_password="!PENDING_REGISTRATION")
    _add(db, DoctorClinicMembership(doctor_user_id=doctor.id, clinic_id=clinic.id, status="invited"))

    result = clinic_admin.verify_doctor_in_clinic(
        doctor_user_id=doctor.id, request=DoctorVerificationRequest(approve=False, note="Diploma missing"),
        db=db, current_user=_clinic_admin(db), clinic_id=clinic.id,
    )

    assert result.status == "rejected"


def test_system_admin_still_governs_an_invited_doctor(db):
    clinic_a, clinic_b = _clinic(db, "clinic-a"), _clinic(db, "clinic-b")
    doctor = _established_doctor(db, "+998904443322")
    _add(db, DoctorClinicMembership(doctor_user_id=doctor.id, clinic_id=clinic_a.id, status="active"))
    _add(db, DoctorClinicMembership(doctor_user_id=doctor.id, clinic_id=clinic_b.id, status="invited"))
    system_admin = _add(db, User(role="admin", is_active=True))

    clinic_admin.verify_doctor_in_clinic(
        doctor_user_id=doctor.id, request=DoctorVerificationRequest(approve=False, note="no"),
        db=db, current_user=system_admin, clinic_id=clinic_b.id,
    )
    result = clinic_admin.reset_clinic_doctor_password(
        doctor_user_id=doctor.id, db=db, current_user=system_admin, clinic_id=clinic_b.id,
    )

    assert _profile(db, doctor.id).is_verified is False
    assert verify_password(result.temporary_password, db.get(User, doctor.id).hashed_password)


# ─── Changing a doctor's account needs a password reset's authority ─────────
# Name, phone and active flag live on the platform-wide User: a new phone is
# where the forgot-password OTP goes, and is_active=False locks them out everywhere.


def _patch(db, admin_user, clinic_id, doctor_user_id, **fields):
    return clinic_admin.update_clinic_doctor(
        doctor_user_id=doctor_user_id, payload=ClinicDoctorUpdate(**fields),
        db=db, current_user=admin_user, clinic_id=clinic_id,
    )


@pytest.mark.parametrize("fields", [
    {"phone": "+998907770000"}, {"full_name": "Someone Else"}, {"is_active": False},
])
def test_an_invitation_does_not_let_a_clinic_admin_change_another_clinics_doctors_account(db, fields):
    clinic_a, clinic_b = _clinic(db, "clinic-a"), _clinic(db, "clinic-b")
    doctor = _established_doctor(db, "+998904443399")
    _add(db, DoctorClinicMembership(doctor_user_id=doctor.id, clinic_id=clinic_a.id, status="active"))
    admin_b = _clinic_admin(db)
    _invite(db, admin_b, clinic_b.id, "+998904443399")

    with pytest.raises(AppException) as exc:
        _patch(db, admin_b, clinic_b.id, doctor.id, **fields)
    db.rollback()

    user = db.get(User, doctor.id)
    assert (exc.value.status_code, exc.value.code) == (403, "DOCTOR_INVITATION_NOT_ACCEPTED")
    assert (user.phone, user.full_name, user.is_active) == ("+998904443399", "Dr. X", True)


def test_a_clinic_admin_cannot_change_the_account_of_a_doctor_who_works_elsewhere(db):
    own, other = _clinic(db, "clinic-a"), _clinic(db, "clinic-b")
    doctor = _doctor(db, own.id, verified=True)
    _add(db, DoctorClinicMembership(doctor_user_id=doctor.id, clinic_id=other.id, status="active"))

    with pytest.raises(AppException) as exc:
        _patch(db, _clinic_admin(db), own.id, doctor.id, phone="+998907770000")
    db.rollback()

    assert (exc.value.status_code, exc.value.code) == (403, "DOCTOR_ACCOUNT_CHANGE_NOT_ALLOWED")
    assert db.get(User, doctor.id).phone == "+998900000000"


def test_a_clinic_admin_can_change_the_account_of_a_doctor_only_they_have(db):
    clinic = _clinic(db)
    doctor = _doctor(db, clinic.id, verified=True)

    result = _patch(db, _clinic_admin(db), clinic.id, doctor.id,
                    phone="+998907770000", full_name="Dr. Renamed")

    assert (result.phone, result.full_name) == ("+998907770000", "Dr. Renamed")


def test_a_clinic_admin_can_reactivate_a_doctor_they_deactivated(db):
    clinic = _clinic(db)
    doctor = _doctor(db, clinic.id, verified=True)
    admin_user = _clinic_admin(db)
    _patch(db, admin_user, clinic.id, doctor.id, is_active=False)

    result = _patch(db, admin_user, clinic.id, doctor.id, is_active=True)

    assert result.is_active is True


def test_a_title_change_needs_only_the_invitation(db):
    clinic_a, clinic_b = _clinic(db, "clinic-a"), _clinic(db, "clinic-b")
    doctor = _established_doctor(db, "+998904443399")
    _add(db, DoctorClinicMembership(doctor_user_id=doctor.id, clinic_id=clinic_a.id, status="active"))
    admin_b = _clinic_admin(db)
    _invite(db, admin_b, clinic_b.id, "+998904443399")

    result = _patch(db, admin_b, clinic_b.id, doctor.id, title="Consultant", employment_type="contractor")

    assert (result.title, result.employment_type) == ("Consultant", "contractor")


def test_system_admin_can_change_the_account_of_a_doctor_who_works_elsewhere(db):
    clinic_a, clinic_b = _clinic(db, "clinic-a"), _clinic(db, "clinic-b")
    doctor = _established_doctor(db, "+998904443399")
    _add(db, DoctorClinicMembership(doctor_user_id=doctor.id, clinic_id=clinic_a.id, status="active"))
    _add(db, DoctorClinicMembership(doctor_user_id=doctor.id, clinic_id=clinic_b.id, status="invited"))
    system_admin = _add(db, User(role="admin", is_active=True))

    result = _patch(db, system_admin, clinic_b.id, doctor.id, phone="+998907770000")

    assert result.phone == "+998907770000"


# ─── One-time credentials on doctor creation ───────────────────────────────


def test_new_doctor_gets_one_time_credentials_that_never_reach_logs_or_sms(db, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    sent = []
    monkeypatch.setattr(clinic_admin, "enqueue_sms", lambda *a, **kw: sent.append(kw))
    clinic = _clinic(db)

    result = clinic_admin.create_clinic_doctor(
        doctor_data=ClinicDoctorCreate(full_name="Dr. New", phone="+998901112233"),
        db=db, current_user=_clinic_admin(db), clinic_id=clinic.id,
    )

    user = db.get(User, result.user_id)
    assert result.login == "+998901112233"
    assert result.must_change_password is True
    assert verify_password(result.temporary_password, user.hashed_password)
    assert result.temporary_password not in caplog.text
    assert sent and all(result.temporary_password not in str(kw) for kw in sent)


def test_inviting_a_doctor_who_has_a_password_returns_no_credentials(db):
    clinic = _clinic(db)
    doctor = _add(db, User(role="doctor", is_active=True, full_name="Dr. Old", hashed_password="real-hash"))
    doctor.phone = "+998907778899"
    db.commit()

    result = clinic_admin.create_clinic_doctor(
        doctor_data=ClinicDoctorCreate(full_name="Dr. Old", phone="+998907778899"),
        db=db, current_user=_clinic_admin(db), clinic_id=clinic.id,
    )

    assert result.temporary_password is None
    assert db.get(User, doctor.id).hashed_password == "real-hash"


@pytest.mark.parametrize("tie_elsewhere", ["active", "left"])
def test_no_password_is_issued_for_a_never_activated_doctor_another_clinic_has(db, monkeypatch, tie_elsewhere):
    sent = []
    monkeypatch.setattr(clinic_admin, "enqueue_sms", lambda *a, **kw: sent.append(kw))
    clinic_a, clinic_b = _clinic(db, "clinic-a"), _clinic(db, "clinic-b")
    doctor = _established_doctor(db, "+998905556677", hashed_password="!PENDING_REGISTRATION")
    _add(db, DoctorClinicMembership(doctor_user_id=doctor.id, clinic_id=clinic_a.id, status=tie_elsewhere))

    result = clinic_admin.create_clinic_doctor(
        doctor_data=ClinicDoctorCreate(full_name="Whoever", phone="+998905556677"),
        db=db, current_user=_clinic_admin(db), clinic_id=clinic_b.id,
    )

    user = db.get(User, doctor.id)
    assert result.action == "invited"
    assert (result.login, result.temporary_password, result.password_expires_at) == (None, None, None)
    assert result.must_change_password is False
    assert (user.hashed_password, user.must_change_password) == ("!PENDING_REGISTRATION", False)
    # The doctor still gets their own setup link, as before temporary passwords.
    assert result.sms_dispatched is True
    assert [kw["phone"] for kw in sent] == ["+998905556677"]


def test_the_setup_link_ends_sessions_opened_with_the_temporary_password(db):
    clinic = _clinic(db)
    result = clinic_admin.create_clinic_doctor(
        doctor_data=ClinicDoctorCreate(full_name="Dr. New", phone="+998901112233"),
        db=db, current_user=_clinic_admin(db), clinic_id=clinic.id,
    )
    now = datetime.now(timezone.utc)
    # A session opened with the temporary password (gated while the flag is set).
    _add(db, UserSession(user_id=result.user_id, token_hash="h", is_active=True, created_at=now,
                         last_seen_at=now, expires_at=now + timedelta(days=1)))
    token = db.query(PasswordSetupToken).filter(PasswordSetupToken.user_id == result.user_id,
                                                PasswordSetupToken.is_used.is_(False)).one()

    auth.setup_password.__wrapped__(
        request=SimpleNamespace(),
        payload=auth.SetupPasswordRequest(token=token.token, new_password="Str0ngPass!"),
        db=db,
    )

    user = db.get(User, result.user_id)
    assert user.must_change_password is False
    assert db.query(UserSession).filter(UserSession.user_id == user.id,
                                        UserSession.is_active.is_(True)).count() == 0


# ─── Password reset ─────────────────────────────────────────────────────────


def test_doctor_reset_revokes_every_session_and_audits_without_the_password(db):
    clinic = _clinic(db)
    doctor = _doctor(db, clinic.id, verified=True)
    now = datetime.now(timezone.utc)
    _add(db, UserSession(user_id=doctor.id, token_hash="h", is_active=True, created_at=now,
                         last_seen_at=now, expires_at=now + timedelta(days=1)))

    result = clinic_admin.reset_clinic_doctor_password(
        doctor_user_id=doctor.id, db=db, current_user=_clinic_admin(db), clinic_id=clinic.id,
    )

    assert verify_password(result.temporary_password, db.get(User, doctor.id).hashed_password)
    assert db.query(UserSession).filter(UserSession.is_active.is_(True)).count() == 0
    audits = db.query(AuditLog).all()
    assert audits and all(result.temporary_password not in (a.detail or "") for a in audits)


def test_clinic_admin_cannot_reset_a_doctor_who_works_elsewhere(db):
    own, other = _clinic(db, "clinic-a"), _clinic(db, "clinic-b")
    doctor = _doctor(db, own.id, verified=True)
    _add(db, DoctorClinicMembership(doctor_user_id=doctor.id, clinic_id=other.id, status="active"))

    with pytest.raises(AppException) as exc:
        clinic_admin.reset_clinic_doctor_password(
            doctor_user_id=doctor.id, db=db, current_user=_clinic_admin(db), clinic_id=own.id,
        )
    assert exc.value.code == "PASSWORD_RESET_NOT_ALLOWED"


def test_system_admin_can_reset_a_doctor_who_works_elsewhere(db):
    own, other = _clinic(db, "clinic-a"), _clinic(db, "clinic-b")
    doctor = _doctor(db, own.id, verified=True)
    _add(db, DoctorClinicMembership(doctor_user_id=doctor.id, clinic_id=other.id, status="active"))
    system_admin = _add(db, User(role="admin", is_active=True))

    result = clinic_admin.reset_clinic_doctor_password(
        doctor_user_id=doctor.id, db=db, current_user=system_admin, clinic_id=own.id,
    )

    assert verify_password(result.temporary_password, db.get(User, doctor.id).hashed_password)


# ─── Resolving a pending specialty change ──────────────────────────────────


def _pending_change(db, doctor_user_id, requested="neurology"):
    profile = _profile(db, doctor_user_id)
    _add(db, DoctorSpecialtyAudit(
        doctor_id=profile.id, changed_by_user_id=doctor_user_id,
        previous_specialty=profile.specialty, requested_specialty=requested,
        previous_status=profile.specialty_status, resulting_status="pending_review",
        reason="specialty_change_requires_review",
        # v1135: a request carries its own state; the doctor's request path sets it
        # (request_specialty_change) and the migration backfills older rows.
        request_state="open",
    ))


def test_approving_a_pending_change_applies_it(db):
    clinic = _clinic(db)
    doctor = _doctor(db, clinic.id, verified=True, specialty="orthopedics", specialty_status="verified")
    _pending_change(db, doctor.id)

    result = admin.review_doctor_specialty_change(
        doctor_user_id=doctor.id, payload=DoctorSpecialtyReviewRequest(approve=True),
        current_user=_system_admin(db), db=db,
    )

    assert result.specialty == "neurology"
    assert pending_specialty_change(db, _profile(db, doctor.id)) is None


def test_rejecting_keeps_the_old_value_and_closes_the_request(db):
    clinic = _clinic(db)
    doctor = _doctor(db, clinic.id, verified=True, specialty="orthopedics", specialty_status="verified")
    _pending_change(db, doctor.id)

    admin.review_doctor_specialty_change(
        doctor_user_id=doctor.id,
        payload=DoctorSpecialtyReviewRequest(approve=False, reason="Diploma is in orthopedics"),
        current_user=_system_admin(db), db=db,
    )

    assert _profile(db, doctor.id).specialty == "orthopedics"
    assert pending_specialty_change(db, _profile(db, doctor.id)) is None


def test_rejection_needs_a_reason():
    with pytest.raises(ValidationError):
        DoctorSpecialtyReviewRequest(approve=False)


def test_review_without_a_pending_change_is_not_found(db):
    clinic = _clinic(db)
    doctor = _doctor(db, clinic.id, verified=True)
    with pytest.raises(AppException) as exc:
        admin.review_doctor_specialty_change(
            doctor_user_id=doctor.id, payload=DoctorSpecialtyReviewRequest(approve=True),
            current_user=_system_admin(db), db=db,
        )
    assert exc.value.code == "SPECIALTY_REVIEW_NOT_FOUND"


def test_a_clinic_admin_cannot_review_a_specialty_change(db):
    clinic = _clinic(db)
    doctor = _doctor(db, clinic.id, verified=True, specialty="orthopedics", specialty_status="verified")
    _pending_change(db, doctor.id)
    with pytest.raises(AppException) as exc:
        clinic_admin.review_clinic_doctor_specialty(
            doctor_user_id=doctor.id, payload=DoctorSpecialtyReviewRequest(approve=True),
            db=db, current_user=_clinic_admin(db), clinic_id=clinic.id,
        )
    assert (exc.value.status_code, exc.value.code) == (403, "SPECIALTY_CONFIRMED_BY_SYSTEM_ADMIN")
    assert pending_specialty_change(db, _profile(db, doctor.id)) is not None


def test_an_unchanged_resubmit_does_not_bury_a_pending_change(db):
    clinic = _clinic(db)
    doctor = _doctor(db, clinic.id, verified=True, specialty="orthopedics", specialty_status="verified")
    _pending_change(db, doctor.id)

    eb_feed.declare_profession(
        data=eb_feed.DoctorProfessionIn(specialty="orthopedics"),
        current_user=doctor, db=db,
    )

    still_pending = pending_specialty_change(db, _profile(db, doctor.id))
    assert still_pending is not None
    assert still_pending.requested_specialty == "neurology"

    result = admin.review_doctor_specialty_change(
        doctor_user_id=doctor.id, payload=DoctorSpecialtyReviewRequest(approve=True),
        current_user=_system_admin(db), db=db,
    )
    assert result.specialty == "neurology"


def test_a_clinic_admin_can_see_a_specialty_change_waiting_for_review(db):
    clinic = _clinic(db)
    doctor = _doctor(db, clinic.id, verified=True, specialty="orthopedics", specialty_status="verified")
    admin_user = _clinic_admin(db)
    scope = dict(db=db, current_user=admin_user, clinic_id=clinic.id)

    eb_feed.declare_profession(
        data=eb_feed.DoctorProfessionIn(specialty="neurology"), current_user=doctor, db=db,
    )

    detail = clinic_admin.get_clinic_doctor_detail(doctor_user_id=doctor.id, **scope)
    assert detail.specialty == "orthopedics"
    assert detail.specialty_status == "verified"
    assert detail.pending_specialty_change.specialty == "neurology"
    assert detail.pending_specialty_change.subspecialties == []
    assert detail.pending_specialty_change.requested_at is not None
    assert clinic_admin.list_clinic_doctors(**scope).doctors[0].has_pending_specialty_change is True

    # The clinic admin sees the request; the system admin decides it (ADD-SPEC-010).
    admin.review_doctor_specialty_change(
        doctor_user_id=doctor.id, payload=DoctorSpecialtyReviewRequest(approve=True),
        current_user=_system_admin(db), db=db,
    )

    assert clinic_admin.get_clinic_doctor_detail(doctor_user_id=doctor.id, **scope).pending_specialty_change is None
    assert clinic_admin.list_clinic_doctors(**scope).doctors[0].has_pending_specialty_change is False
