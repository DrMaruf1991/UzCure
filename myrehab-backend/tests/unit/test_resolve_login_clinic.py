"""Tests for _resolve_login_clinic's data-derived clinic fallbacks.

Found live by the tenant-membership canary (2026-08-27): nurse and caregiver
sessions resolved to the requested/default clinic because _resolve_login_clinic
had fallbacks only for patient and doctor/clinic_admin. Their data lives in the
visited/linked patient's clinic, so with enforcement on every clinic-scoped
request 403'd. The fix derives nurse clinic from open assigned visits and
caregiver clinic from the active caregiver_link, mirroring the corresponding
branches of build_user_clinic_access_context.
"""

from datetime import date
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.endpoints.auth import _resolve_login_clinic
from app.models.caregiver import CaregiverLink
from app.models.clinic import Clinic
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.nurse_visit import NurseVisit
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from tests.fixture_schema import create_tables

DEFAULT = 1   # the clinic resolve_clinic hands over when nothing is requested
CLINIC_A = 22
INACTIVE = 33

NURSE = 3
CAREGIVER = 5
DOCTOR = 8
GP = 6


def _user(role, uid):
    return SimpleNamespace(id=uid, role=role)


@pytest.fixture
def env(monkeypatch):
    import app.core.encryption as enc

    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("ENCRYPTION_KEY_V1", Fernet.generate_key().decode())
    monkeypatch.setattr(enc, "_encryptor", None)

    engine = create_engine("sqlite:///:memory:")
    create_tables(
        engine,
        [
            Clinic.__table__,
            Patient.__table__,
            PatientEnrollmentEvent.__table__,
            DoctorClinicMembership.__table__,
            CaregiverLink.__table__,
            NurseVisit.__table__,
        ],
    )
    s = sessionmaker(bind=engine)()
    s.add_all(
        [
            Clinic(id=DEFAULT, name="Default", slug="default", is_active=True),
            Clinic(id=CLINIC_A, name="QA", slug="qa", is_active=True),
            Clinic(id=INACTIVE, name="Closed", slug="closed", is_active=False),
        ]
    )
    s.commit()
    try:
        yield SimpleNamespace(db=s)
    finally:
        s.close()


def _clinic(env, cid):
    return env.db.query(Clinic).get(cid)


def _add_patient(env, user_id, clinic_id, status="active"):
    p = Patient(user_id=user_id, clinic_id=clinic_id, enrollment_status=status)
    env.db.add(p)
    env.db.commit()
    return p


def _add_visit(env, patient, nurse_id, status="scheduled"):
    env.db.add(
        NurseVisit(
            patient_id=patient.id,
            patient_name="P",
            patient_address="A",
            visit_type="patronage",
            scheduled_date=date.today(),
            scheduled_time="09:00",
            assigned_nurse="N",
            assigned_nurse_user_id=nurse_id,
            status=status,
        )
    )
    env.db.commit()


def _add_link(env, patient, caregiver_id, active=True):
    env.db.add(
        CaregiverLink(
            patient_id=patient.id,
            caregiver_user_id=caregiver_id,
            caregiver_name="C",
            is_active=active,
        )
    )
    env.db.commit()


# --- nurse ---------------------------------------------------------------------
def test_nurse_resolves_to_open_visit_clinic(env):
    _add_visit(env, _add_patient(env, 100, CLINIC_A), NURSE)
    got = _resolve_login_clinic(env.db, _user("nurse", NURSE), _clinic(env, DEFAULT))
    assert got.id == CLINIC_A


def test_nurse_keeps_requested_clinic_when_visits_exist_there(env):
    _add_visit(env, _add_patient(env, 100, DEFAULT), NURSE)
    _add_visit(env, _add_patient(env, 101, CLINIC_A), NURSE)
    got = _resolve_login_clinic(env.db, _user("nurse", NURSE), _clinic(env, DEFAULT))
    assert got.id == DEFAULT


@pytest.mark.parametrize("status", ["completed", "cancelled"])
def test_nurse_terminated_visits_do_not_move_the_clinic(env, status):
    _add_visit(env, _add_patient(env, 100, CLINIC_A), NURSE, status=status)
    got = _resolve_login_clinic(env.db, _user("nurse", NURSE), _clinic(env, DEFAULT))
    assert got.id == DEFAULT


def test_nurse_inactive_visit_clinic_falls_back_to_requested(env):
    _add_visit(env, _add_patient(env, 100, INACTIVE), NURSE)
    got = _resolve_login_clinic(env.db, _user("nurse", NURSE), _clinic(env, DEFAULT))
    assert got.id == DEFAULT


def test_nurse_without_visits_keeps_requested(env):
    got = _resolve_login_clinic(env.db, _user("nurse", NURSE), _clinic(env, DEFAULT))
    assert got.id == DEFAULT


# --- caregiver -----------------------------------------------------------------
def test_caregiver_resolves_to_linked_patient_clinic(env):
    _add_link(env, _add_patient(env, 100, CLINIC_A), CAREGIVER)
    got = _resolve_login_clinic(env.db, _user("caregiver", CAREGIVER), _clinic(env, DEFAULT))
    assert got.id == CLINIC_A


def test_caregiver_keeps_requested_clinic_when_linked_there(env):
    _add_link(env, _add_patient(env, 100, DEFAULT), CAREGIVER)
    _add_link(env, _add_patient(env, 101, CLINIC_A), CAREGIVER)
    got = _resolve_login_clinic(env.db, _user("caregiver", CAREGIVER), _clinic(env, DEFAULT))
    assert got.id == DEFAULT


def test_caregiver_inactive_link_keeps_requested(env):
    _add_link(env, _add_patient(env, 100, CLINIC_A), CAREGIVER, active=False)
    got = _resolve_login_clinic(env.db, _user("caregiver", CAREGIVER), _clinic(env, DEFAULT))
    assert got.id == DEFAULT


def test_caregiver_inactive_patient_enrollment_keeps_requested(env):
    _add_link(env, _add_patient(env, 100, CLINIC_A, status="discharged"), CAREGIVER)
    got = _resolve_login_clinic(env.db, _user("caregiver", CAREGIVER), _clinic(env, DEFAULT))
    assert got.id == DEFAULT


# --- unchanged roles -----------------------------------------------------------
def test_gp_keeps_requested_clinic(env):
    got = _resolve_login_clinic(env.db, _user("gp", GP), _clinic(env, DEFAULT))
    assert got.id == DEFAULT


def test_admin_keeps_requested_clinic(env):
    got = _resolve_login_clinic(env.db, _user("admin", 7), _clinic(env, CLINIC_A))
    assert got.id == CLINIC_A


def test_doctor_membership_fallback_still_works(env):
    env.db.add(
        DoctorClinicMembership(doctor_user_id=DOCTOR, clinic_id=CLINIC_A, status="active")
    )
    env.db.commit()
    got = _resolve_login_clinic(env.db, _user("doctor", DOCTOR), _clinic(env, DEFAULT))
    assert got.id == CLINIC_A
