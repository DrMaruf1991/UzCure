"""Role-matrix tests for the canonical per-patient access guard (assert_patient_access).

Proves the tenant/ownership boundary: each role may reach a patient only through
its legitimate relationship, and cross-clinic / cross-patient / unrelated access
is denied. Uses an in-memory SQLite DB with only the four relationship tables the
guard queries; the "user" is a lightweight stand-in (the guard reads role/id and
queries by id — it never touches the users table).
"""

import datetime
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.api.deps.patient_access import assert_patient_access
from app.models.caregiver import CaregiverLink
from app.models.doctor_patient import DoctorPatient
from app.models.nurse_visit import NurseVisit
from app.models.territory import (
    CareOrganizationMember,
    TerritorialAssignment,
)
from app.models.patient import Patient
from tests.fixture_schema import create_tables

CLINIC_A, CLINIC_B = 1, 2
PATIENT_ID = 500
PATIENT_USER_ID = 10
DOCTOR_ID = 20
NURSE_ID = 30
CAREGIVER_ID = 40


def _user(role, uid):
    return SimpleNamespace(id=uid, role=role)


@pytest.fixture
def db(monkeypatch):
    # CaregiverLink.caregiver_name is EncryptedString -> needs a test key.
    import app.core.encryption as enc

    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("ENCRYPTION_KEY_V1", Fernet.generate_key().decode())
    monkeypatch.setattr(enc, "_encryptor", None)

    engine = create_engine("sqlite:///:memory:")
    create_tables(
        engine,
        [
            Patient.__table__,
            DoctorPatient.__table__,
            NurseVisit.__table__,
            # The nurse and GP branches of assert_patient_access consult the
            # territorial tables, so a subset schema must include them or the
            # guard fails on a missing table instead of denying access.
            TerritorialAssignment.__table__,
            CareOrganizationMember.__table__,
            CaregiverLink.__table__,
        ],
    )
    s = sessionmaker(bind=engine)()
    # Patient 500 belongs to user 10 in clinic A.
    s.add(Patient(id=PATIENT_ID, user_id=PATIENT_USER_ID, clinic_id=CLINIC_A))
    # Doctor 20 actively assigned to patient 500 in clinic A.
    s.add(
        DoctorPatient(
            doctor_id=DOCTOR_ID, patient_id=PATIENT_ID, clinic_id=CLINIC_A, status="active"
        )
    )
    # Nurse 30 has a visit for patient 500.
    s.add(
        NurseVisit(
            patient_id=PATIENT_ID,
            assigned_nurse_user_id=NURSE_ID,
            assigned_nurse="Nurse",
            patient_name="x",
            patient_address="x",
            visit_type="micro_visit",
            scheduled_date=datetime.date.today(),
            scheduled_time="09:00",
        )
    )
    # Caregiver 40 has an active, ACCEPTED link to patient 500. (The fixture used to
    # omit accepted_at; access now requires acceptance - backend-o1-caregiver-pending-
    # but-authorized - so an unaccepted link is its own denied case below.)
    s.add(
        CaregiverLink(
            patient_id=PATIENT_ID,
            caregiver_user_id=CAREGIVER_ID,
            caregiver_name="Carer",
            is_active=True,
            accepted_at=datetime.datetime.now(datetime.timezone.utc),
        )
    )
    s.commit()
    try:
        yield s
    finally:
        s.close()


def _allowed(db, user, clinic=CLINIC_A):
    assert_patient_access(db, user, PATIENT_ID, clinic)  # must not raise


def _denied(db, user, clinic=CLINIC_A):
    with pytest.raises(HTTPException) as ei:
        assert_patient_access(db, user, PATIENT_ID, clinic)
    assert ei.value.status_code == 403


# --- admin -----------------------------------------------------------------
def test_admin_denied_everywhere(db):
    """Until 2026-09-29 this pinned the opposite ("admin spans clinics").
    Owner rule: system administration does not automatically become clinical
    access. The admin administers enrollments at /api/admin/patients and reads
    no chart through the per-patient guard, in any clinic."""
    _denied(db, _user("admin", 999))
    _denied(db, _user("admin", 999), clinic=CLINIC_B)


# --- patient ---------------------------------------------------------------
def test_patient_own_allowed(db):
    _allowed(db, _user("patient", PATIENT_USER_ID))


def test_patient_other_denied(db):
    _denied(db, _user("patient", 9999))


def test_patient_wrong_clinic_denied(db):
    _denied(db, _user("patient", PATIENT_USER_ID), clinic=CLINIC_B)


# --- doctor ----------------------------------------------------------------
def test_doctor_assigned_allowed(db):
    _allowed(db, _user("doctor", DOCTOR_ID))


def test_doctor_unassigned_denied(db):
    _denied(db, _user("doctor", 9999))


def test_doctor_cross_clinic_denied(db):
    # Assigned in clinic A; a spoofed clinic B context must not grant access.
    _denied(db, _user("doctor", DOCTOR_ID), clinic=CLINIC_B)


# --- nurse -----------------------------------------------------------------
def test_nurse_with_visit_allowed(db):
    _allowed(db, _user("nurse", NURSE_ID))


def test_nurse_without_visit_denied(db):
    _denied(db, _user("nurse", 9999))


# --- caregiver -------------------------------------------------------------
def test_caregiver_active_link_allowed(db):
    _allowed(db, _user("caregiver", CAREGIVER_ID))


def test_caregiver_no_link_denied(db):
    _denied(db, _user("caregiver", 9999))


def test_caregiver_pending_link_denied(db):
    """The patient's Family screen shows this link as "pending"; it must grant nothing."""
    db.execute(
        text("UPDATE caregiver_links SET accepted_at = NULL WHERE caregiver_user_id = :c"),
        {"c": CAREGIVER_ID},
    )
    _denied(db, _user("caregiver", CAREGIVER_ID))


def test_caregiver_inactive_link_denied(db):
    db.execute(
        text("UPDATE caregiver_links SET is_active = 0 WHERE caregiver_user_id = :c"),
        {"c": CAREGIVER_ID},
    )
    _denied(db, _user("caregiver", CAREGIVER_ID))


# --- clinic_admin ----------------------------------------------------------
def test_clinic_admin_patient_in_clinic_allowed(db):
    _allowed(db, _user("clinic_admin", 777))


def test_clinic_admin_other_clinic_denied(db):
    _denied(db, _user("clinic_admin", 777), clinic=CLINIC_B)


# --- unknown / no role -----------------------------------------------------
def test_unknown_role_denied(db):
    _denied(db, _user("intern", 1))
    _denied(db, _user(None, 1))


def test_guard_is_wired_on_previously_unguarded_routes():
    """Regression guard: these routes were live IDOR holes; they must keep the
    require_patient_access dependency. Fails loudly if anyone drops it."""
    from app.api.deps import require_patient_access  # noqa: F401
    from app.api.endpoints import caregivers, service_hub

    expected = [
        (
            service_hub.router,
            {
                "get_patient_progress",
                "get_pain_trend",
                "check_red_flags",
            },
        ),
        (caregivers.router, {"get_patient_observations"}),
    ]
    for router, fns in expected:
        found = {}
        for r in router.routes:
            ep = getattr(r, "endpoint", None)
            if ep and ep.__name__ in fns:
                found[ep.__name__] = "require_patient_access" in [
                    d.call.__name__ for d in r.dependant.dependencies
                ]
        for fn in fns:
            assert found.get(fn) is True, f"{fn} missing require_patient_access guard"
