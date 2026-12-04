"""Regression: /api/plans/feedback/{trends,history}/{plan_id} IDOR.

Before the fix, get_feedback_trends had NO ownership check (clinic scoping only)
and get_feedback_history checked ownership only for role=='patient'. Any
authenticated user in the clinic could read another patient's pain/red-flag/
completion trends by enumerating plan_id. Reproduced live on prod against
plans owned by other patients (all returned HTTP 200).

These tests drive the real handler functions and assert the canonical guard
(assert_patient_access) now denies non-owners for EVERY role and still allows
the legitimate owner/assignee.
"""

import datetime
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.caregiver import CaregiverLink
from app.models.doctor_patient import DoctorPatient
from app.models.nurse_visit import NurseVisit
from app.models.territory import (
    CareOrganizationMember,
    TerritorialAssignment,
)
from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan
from app.models.daily_log import DailyLog
from app.api.endpoints.feedback_processing import (
    get_feedback_trends,
    get_feedback_history,
)
from tests.fixture_schema import create_tables

CLINIC_A = 1
OWNER_PATIENT_ID = 500
OWNER_USER_ID = 10
OTHER_PATIENT_ID = 501
OTHER_USER_ID = 11
ASSIGNED_DOCTOR_ID = 20
UNASSIGNED_DOCTOR_ID = 21
PLAN_ID = 900  # belongs to OWNER_PATIENT_ID


def _user(role, uid):
    return SimpleNamespace(id=uid, role=role)


@pytest.fixture
def db(monkeypatch):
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
            RehabPlan.__table__,
            DailyLog.__table__,
        ],
    )
    s = sessionmaker(bind=engine)()
    s.add(Patient(id=OWNER_PATIENT_ID, user_id=OWNER_USER_ID, clinic_id=CLINIC_A))
    s.add(Patient(id=OTHER_PATIENT_ID, user_id=OTHER_USER_ID, clinic_id=CLINIC_A))
    # Doctor 20 is assigned to the OWNER patient (not the caller in the "other" tests).
    s.add(
        DoctorPatient(
            doctor_id=ASSIGNED_DOCTOR_ID,
            patient_id=OWNER_PATIENT_ID,
            clinic_id=CLINIC_A,
            status="active",
        )
    )
    # The plan under test belongs to the OWNER patient, in clinic A.
    s.add(
        RehabPlan(
            id=PLAN_ID,
            patient_id=OWNER_PATIENT_ID,
            clinic_id=CLINIC_A,
            diagnosis="Test diagnosis",
            status="draft",
        )
    )
    s.commit()
    try:
        yield s
    finally:
        s.close()


def _expect_denied(callable_):
    with pytest.raises(HTTPException) as ei:
        callable_()
    assert ei.value.status_code == 403


# ---- trends (had NO ownership check) --------------------------------------
def test_trends_other_patient_denied(db):
    """A patient reading a plan that belongs to a DIFFERENT patient -> 403."""
    _expect_denied(
        lambda: get_feedback_trends(PLAN_ID, db, _user("patient", OTHER_USER_ID), CLINIC_A)
    )


def test_trends_unassigned_doctor_denied(db):
    _expect_denied(
        lambda: get_feedback_trends(PLAN_ID, db, _user("doctor", UNASSIGNED_DOCTOR_ID), CLINIC_A)
    )


def test_trends_nurse_without_visit_denied(db):
    _expect_denied(lambda: get_feedback_trends(PLAN_ID, db, _user("nurse", 99), CLINIC_A))


def test_trends_caregiver_without_link_denied(db):
    _expect_denied(lambda: get_feedback_trends(PLAN_ID, db, _user("caregiver", 99), CLINIC_A))


def test_trends_owner_patient_allowed(db):
    out = get_feedback_trends(PLAN_ID, db, _user("patient", OWNER_USER_ID), CLINIC_A)
    assert out["plan_id"] == PLAN_ID


def test_trends_assigned_doctor_allowed(db):
    out = get_feedback_trends(PLAN_ID, db, _user("doctor", ASSIGNED_DOCTOR_ID), CLINIC_A)
    assert out["plan_id"] == PLAN_ID


# ---- history (ownership only checked for patient role before) -------------
def test_history_unassigned_doctor_denied(db):
    _expect_denied(
        lambda: get_feedback_history(
            PLAN_ID, 7, db, _user("doctor", UNASSIGNED_DOCTOR_ID), CLINIC_A
        )
    )


def test_history_other_patient_denied(db):
    _expect_denied(
        lambda: get_feedback_history(PLAN_ID, 7, db, _user("patient", OTHER_USER_ID), CLINIC_A)
    )


def test_history_owner_patient_allowed(db):
    out = get_feedback_history(PLAN_ID, 7, db, _user("patient", OWNER_USER_ID), CLINIC_A)
    assert out["plan_id"] == PLAN_ID
