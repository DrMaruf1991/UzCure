from datetime import datetime, timedelta, timezone

from app.models.caregiver import CaregiverAlert, CaregiverLink
from app.models.clinic import Clinic
from app.models.clinic_domain import ClinicDomain
from app.models.doctor import Doctor
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.doctor_patient import DoctorPatient
from app.models.doctor_patient_assignment_event import DoctorPatientAssignmentEvent
from app.models.doctor_review import DoctorReview
from app.models.invite_token import InviteStatus, InviteToken
from app.models.patient import Patient, PatientEnrollment
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.pending_registration import PendingRegistration
from app.models.user import User
from app.models.user_session import UserSession


def _column_names(model) -> set[str]:
    return set(model.__table__.columns.keys())


def test_user_model_core_contract():
    cols = _column_names(User)
    # Users are fully phone-based (encrypted_phone + phone_hash). Legacy
    # email/email_verified columns were removed in v923.
    assert {"id", "encrypted_phone", "phone_hash", "role", "is_active", "phone_verified"} <= cols
    assert "email" not in cols
    assert "email_verified" not in cols


def test_user_doctor_profile_relationship_is_viewonly_one_to_one():
    rel = User.__mapper__.relationships["doctor_profile"]
    assert rel.uselist is False
    assert rel.viewonly is True


def test_user_role_helpers_and_verified_doctor_property():
    doctor = User(role="doctor")
    assert doctor.is_doctor is True
    assert doctor.is_admin is False
    assert doctor.is_patient is False
    assert doctor.is_verified_doctor is False

    doctor.doctor_profile = Doctor(is_verified=True)
    assert doctor.is_verified_doctor is True

    patient = User(role="patient")
    patient.doctor_profile = Doctor(is_verified=True)
    assert patient.is_verified_doctor is False


def test_doctor_model_has_identity_and_verification_fields():
    cols = _column_names(Doctor)
    assert {
        "user_id",
        "specialty",
        "public_slug",
        "is_verified",
        "verified_at",
        "verified_by_user_id",
        "is_public_profile",
        "review_count",
        "rating_avg",
    } <= cols


def test_doctor_reviews_relationship_present():
    rel = Doctor.__mapper__.relationships["reviews"]
    assert rel.uselist is True
    assert rel.lazy == "selectin"


def test_patient_model_enrollment_contract_and_alias():
    cols = _column_names(Patient)
    assert {"clinic_id", "user_id", "enrollment_status", "enrolled_at", "discharged_at"} <= cols
    assert PatientEnrollment is Patient


def test_doctor_patient_synonyms_and_active_assignment_property():
    link = DoctorPatient(doctor_id=7, patient_id=11, status="active", episode_ended_at=None)
    assert link.doctor_user_id == 7
    assert link.patient_enrollment_id == 11
    assert link.is_active_assignment is True

    link.doctor_user_id = 13
    assert link.doctor_id == 13

    link.status = "completed"
    assert link.is_active_assignment is False


def test_doctor_clinic_membership_unique_constraint_and_repr():
    constraint_names = {c.name for c in DoctorClinicMembership.__table__.constraints}
    assert "uq_doctor_clinic_membership" in constraint_names

    membership = DoctorClinicMembership(doctor_user_id=1, clinic_id=10, status="active")
    assert "doctor=1" in repr(membership)
    assert "clinic=10" in repr(membership)


def test_user_session_contract_and_repr():
    cols = _column_names(UserSession)
    assert {"user_id", "token_hash", "device_info", "is_active", "expires_at", "revoked_at"} <= cols

    session = UserSession(id=5, user_id=9)
    assert repr(session) == "<UserSession(id=5, user_id=9)>"


def test_pending_registration_contract_and_repr():
    cols = _column_names(PendingRegistration)
    assert {"id", "phone", "role", "otp_hash", "otp_expires_at", "attempts", "is_verified"} <= cols

    pending = PendingRegistration(id="r1", phone="+998901234567", is_verified=False)
    assert "id=r1" in repr(pending)
    assert "verified=False" in repr(pending)


def test_invite_token_generate_token_and_create_invite():
    token = InviteToken.generate_token()
    assert len(token) == 64
    int(token, 16)

    invite = InviteToken.create_invite(
        doctor_id=22,
        patient_name="Test Patient",
        patient_phone="+998901111111",
        expires_hours=24,
        plan_id=9,
    )
    assert invite.doctor_id == 22
    assert invite.patient_name == "Test Patient"
    assert invite.patient_phone == "+998901111111"
    assert invite.status == InviteStatus.PENDING
    assert invite.rehab_plan_id == 9
    assert invite.expires_at > datetime.now(timezone.utc)


def test_invite_token_validity_lifecycle_helpers():
    future = datetime.now(timezone.utc) + timedelta(hours=1)
    past = datetime.now(timezone.utc) - timedelta(seconds=1)

    valid = InviteToken(token="a" * 64, status=InviteStatus.PENDING, expires_at=future)
    assert valid.is_valid() is True
    assert valid.is_expired() is False
    assert valid.time_remaining() is not None

    valid.mark_used(patient_id=15)
    assert valid.status == InviteStatus.ACCEPTED
    assert valid.patient_id == 15
    assert valid.used_at is not None
    assert valid.is_valid() is False

    expired = InviteToken(token="b" * 64, status=InviteStatus.PENDING, expires_at=past)
    assert expired.is_valid() is False
    assert expired.is_expired() is True
    assert expired.time_remaining() is None

    cancelled = InviteToken(token="c" * 64, status=InviteStatus.PENDING, expires_at=future)
    cancelled.cancel()
    assert cancelled.status == InviteStatus.CANCELLED
    cancelled.cancel()
    assert cancelled.status == InviteStatus.CANCELLED


def test_caregiver_models_contract():
    link_cols = _column_names(CaregiverLink)
    assert {
        "patient_id",
        "caregiver_user_id",
        "caregiver_name",
        "can_message_doctor",
        "is_active",
    } <= link_cols

    alert_cols = _column_names(CaregiverAlert)
    assert {
        "caregiver_link_id",
        "patient_id",
        "alert_type",
        "severity",
        "title",
        "message",
    } <= alert_cols


def test_enrollment_and_assignment_event_models_contract():
    enrollment_cols = _column_names(PatientEnrollmentEvent)
    assert {
        "patient_id",
        "clinic_id",
        "actor_user_id",
        "event_type",
        "old_status",
        "new_status",
    } <= enrollment_cols

    assignment_cols = _column_names(DoctorPatientAssignmentEvent)
    assert {
        "assignment_id",
        "doctor_id",
        "patient_id",
        "clinic_id",
        "event_type",
    } <= assignment_cols


def test_doctor_review_has_rating_constraint_and_expected_fields():
    cols = _column_names(DoctorReview)
    assert {
        "doctor_user_id",
        "patient_id",
        "clinic_id",
        "rating",
        "is_anonymized",
        "is_public",
    } <= cols

    constraint_names = {c.name for c in DoctorReview.__table__.constraints}
    assert "ck_doctor_reviews_rating_1_5" in constraint_names


def test_clinic_and_domain_models_contract_and_repr():
    clinic_cols = _column_names(Clinic)
    assert {"name", "slug", "country", "is_active", "plan_tier"} <= clinic_cols
    clinic = Clinic(id=3, slug="demo")
    assert repr(clinic) == "<Clinic(id=3, slug=demo)>"

    domain_cols = _column_names(ClinicDomain)
    assert {"clinic_id", "domain", "is_primary", "is_active"} <= domain_cols
    domain = ClinicDomain(id=4, clinic_id=3, domain="api.demo.uz")
    assert "api.demo.uz" in repr(domain)
