"""Tests for flag-gated tenant-membership enforcement in get_current_clinic_id.

The active clinic can be selected via the client X-Clinic-Slug header; the
enforcement (behind FEATURE_FLAG_ENFORCE_CLINIC_MEMBERSHIP) rejects an
authenticated user who names a clinic they have no membership/enrollment in.
We control the flag by stubbing feature_flags.is_enabled and the RLS hook, and
call get_current_clinic_id directly (FastAPI Depends defaults are ignored when
the args are passed explicitly).
"""

from types import SimpleNamespace
from datetime import date

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.api.deps.tenant as tenant
from app.api.deps.tenant import ENFORCE_CLINIC_MEMBERSHIP_FLAG, get_current_clinic_id
from app.db.database import Base
from app.models.caregiver import CaregiverLink
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.nurse_visit import NurseVisit
from app.models.territory import (
    CareOrganizationMember,
    TerritorialAssignment,
)

CLINIC_A = 1
CLINIC_B = 2
DOCTOR_MEMBER = 20
DOCTOR_OUTSIDER = 99
PATIENT_ENROLLED_USER = 10
PATIENT_OUTSIDER_USER = 88
CAREGIVER_LINKED_USER = 40
NURSE_ASSIGNED_USER = 30
NURSE_OUTSIDER_USER = 31


class _Flag:
    """Controllable stand-in for feature_flags.is_enabled."""

    def __init__(self):
        self.value = False
        self.last_flag = None

    def __call__(self, flag_name, user_id=None, clinic_id=None, db=None):
        self.last_flag = flag_name
        return self.value


def _user(role, uid):
    return SimpleNamespace(id=uid, role=role)


@pytest.fixture
def env(monkeypatch):
    import app.core.encryption as enc

    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("ENCRYPTION_KEY_V1", Fernet.generate_key().decode())
    monkeypatch.setattr(enc, "_encryptor", None)

    flag = _Flag()
    # is_enabled is imported lazily inside get_current_clinic_id -> patch the module attr.
    monkeypatch.setattr("app.services.feature_flags.is_enabled", flag)
    # Neutralise the RLS hook (its own flag is off; make the test independent of it).
    monkeypatch.setattr(tenant, "set_current_clinic", lambda *_a, **_k: None, raising=False)
    monkeypatch.setattr("app.db.rls_session.set_current_clinic", lambda *_a, **_k: None)

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        engine,
        tables=[
            Patient.__table__,
            PatientEnrollmentEvent.__table__,
            DoctorClinicMembership.__table__,
            CaregiverLink.__table__,
            NurseVisit.__table__,
            # The nurse and GP branches of assert_patient_access consult the
            # territorial tables, so a subset schema must include them or the
            # guard fails on a missing table instead of denying access.
            TerritorialAssignment.__table__,
            CareOrganizationMember.__table__,
        ],
    )
    s = sessionmaker(bind=engine)()
    s.add(DoctorClinicMembership(doctor_user_id=DOCTOR_MEMBER, clinic_id=CLINIC_A, status="active"))
    s.add(Patient(user_id=PATIENT_ENROLLED_USER, clinic_id=CLINIC_A, enrollment_status="active"))
    s.commit()
    patient = s.query(Patient).filter(Patient.user_id == PATIENT_ENROLLED_USER).one()
    s.add_all(
        [
            CaregiverLink(
                patient_id=patient.id,
                caregiver_user_id=CAREGIVER_LINKED_USER,
                caregiver_name="Linked caregiver",
                is_active=True,
            ),
            NurseVisit(
                patient_id=patient.id,
                patient_name="Assigned patient",
                patient_address="Test address",
                visit_type="patronage",
                scheduled_date=date.today(),
                scheduled_time="09:00",
                assigned_nurse="Assigned nurse",
                assigned_nurse_user_id=NURSE_ASSIGNED_USER,
            ),
        ]
    )
    s.commit()
    try:
        yield SimpleNamespace(db=s, flag=flag)
    finally:
        s.close()


def _clinic(cid):
    return SimpleNamespace(id=cid)


def _call(env, user, clinic_id=CLINIC_A):
    return get_current_clinic_id(clinic=_clinic(clinic_id), db=env.db, current_user=user)


# --- flag OFF: completely inert (no enforcement regardless of membership) -----
def test_flag_off_non_member_allowed(env):
    env.flag.value = False
    assert _call(env, _user("doctor", DOCTOR_OUTSIDER)) == CLINIC_A  # would be denied if enforced


def test_flag_off_uses_correct_flag_name(env):
    env.flag.value = False
    _call(env, _user("doctor", DOCTOR_OUTSIDER))
    assert env.flag.last_flag == ENFORCE_CLINIC_MEMBERSHIP_FLAG


# --- flag ON: enforced ---------------------------------------------------------
def test_flag_on_doctor_member_allowed(env):
    env.flag.value = True
    assert _call(env, _user("doctor", DOCTOR_MEMBER)) == CLINIC_A


def test_flag_on_doctor_outsider_denied(env):
    env.flag.value = True
    with pytest.raises(HTTPException) as ei:
        _call(env, _user("doctor", DOCTOR_OUTSIDER))
    assert ei.value.status_code == 403


def test_flag_on_doctor_member_wrong_clinic_denied(env):
    env.flag.value = True
    with pytest.raises(HTTPException) as ei:
        _call(env, _user("doctor", DOCTOR_MEMBER), clinic_id=CLINIC_B)
    assert ei.value.status_code == 403


def test_flag_on_patient_enrolled_allowed(env):
    env.flag.value = True
    assert _call(env, _user("patient", PATIENT_ENROLLED_USER)) == CLINIC_A


def test_flag_on_patient_outsider_denied(env):
    env.flag.value = True
    with pytest.raises(HTTPException) as ei:
        _call(env, _user("patient", PATIENT_OUTSIDER_USER))
    assert ei.value.status_code == 403


def test_flag_on_admin_allowed_any_clinic(env):
    env.flag.value = True
    assert _call(env, _user("admin", 1), clinic_id=CLINIC_B) == CLINIC_B


def test_flag_on_caregiver_linked_patient_clinic_allowed(env):
    env.flag.value = True
    assert _call(env, _user("caregiver", CAREGIVER_LINKED_USER), clinic_id=CLINIC_A) == CLINIC_A


def test_flag_on_caregiver_other_clinic_denied(env):
    env.flag.value = True
    with pytest.raises(HTTPException) as ei:
        _call(env, _user("caregiver", CAREGIVER_LINKED_USER), clinic_id=CLINIC_B)
    assert ei.value.status_code == 403


# --- gp: territorial/per-patient, so clinic context is permitted at this layer --
# GP access is not clinic-membership (app/api/deps/territorial_access.py); a GP
# reaches patients through an active TerritorialAssignment, enforced per-patient
# by require_patient_access. The clinic-membership flag must therefore NOT 403 a
# GP at the clinic layer. Before the gp branch existed it did, which is exactly
# why the flag could not be enabled in production without breaking every GP.
def test_flag_on_gp_allowed_at_clinic_layer(env):
    env.flag.value = True
    assert _call(env, _user("gp", 70)) == CLINIC_A


def test_flag_on_gp_allowed_any_clinic(env):
    # Any clinic: the real boundary for a GP is per-patient territorial access,
    # not this clinic-context check, so clinic selection alone never 403s a GP.
    env.flag.value = True
    assert _call(env, _user("gp", 70), clinic_id=CLINIC_B) == CLINIC_B


def test_flag_off_gp_unchanged(env):
    # Flag OFF stays byte-identical: GP resolves the clinic with no enforcement.
    env.flag.value = False
    assert _call(env, _user("gp", 70), clinic_id=CLINIC_B) == CLINIC_B


# --- unauthenticated: skipped even when flag ON --------------------------------
def test_flag_on_unauthenticated_skipped(env):
    env.flag.value = True
    assert _call(env, None) == CLINIC_A  # no token resolved -> no enforcement


# --- nurse: clinic membership derives from an assigned patient visit -----------
def test_flag_on_nurse_with_assigned_visit_allowed(env):
    env.flag.value = True
    assert _call(env, _user("nurse", NURSE_ASSIGNED_USER)) == CLINIC_A


def test_flag_on_nurse_wrong_clinic_denied(env):
    env.flag.value = True
    with pytest.raises(HTTPException) as ei:
        _call(env, _user("nurse", NURSE_ASSIGNED_USER), clinic_id=CLINIC_B)
    assert ei.value.status_code == 403


def test_flag_on_unassigned_nurse_denied(env):
    env.flag.value = True
    with pytest.raises(HTTPException) as ei:
        _call(env, _user("nurse", NURSE_OUTSIDER_USER))
    assert ei.value.status_code == 403


@pytest.mark.parametrize("visit_status", ["completed", "cancelled"])
def test_flag_on_nurse_with_terminated_visit_denied(env, visit_status):
    env.flag.value = True
    visit = (
        env.db.query(NurseVisit)
        .filter(NurseVisit.assigned_nurse_user_id == NURSE_ASSIGNED_USER)
        .one()
    )
    visit.status = visit_status
    env.db.commit()
    with pytest.raises(HTTPException) as ei:
        _call(env, _user("nurse", NURSE_ASSIGNED_USER))
    assert ei.value.status_code == 403
