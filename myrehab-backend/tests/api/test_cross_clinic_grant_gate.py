"""P0-8 - the cross-clinic referral PERMISSION gate.

origin_clinic_read() is an intentional RLS bypass: it pins app.clinic_id to the
ORIGIN clinic so an authorised viewing clinic can read the origin patient. Its
safety contract is that the ONLY caller (get_cross_clinic_history) must first
prove an ACTIVE, non-revoked cross_clinic_access grant binding the caller's
clinic to that origin patient. These tests prove that gate denies every
unauthorised shape BEFORE the bypass is reached, so cross-clinic reads happen
only "with permission of clinic".

Pure authZ (no RLS): the denial path queries only cross_clinic_access, so an
in-memory SQLite session is sufficient and deterministic.
"""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints.cross_clinic import get_cross_clinic_history
from app.models.cross_clinic_access import CrossClinicAccess
from tests.fixture_schema import create_tables

_ORIGIN = 1  # clinic A (referring)
_VIEWING = 2  # clinic B (caller)
_OTHER = 999  # an unrelated clinic
_SHARED_USER = 100
_ORIGIN_PATIENT = 10


def _session():
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    create_tables(eng, CrossClinicAccess)
    return sessionmaker(bind=eng, expire_on_commit=False)()


def _doctor():
    return SimpleNamespace(id=7, role="doctor")


def _grant(*, viewing=_VIEWING, revoked=None):
    return CrossClinicAccess(
        patient_user_id=_SHARED_USER,
        origin_clinic_id=_ORIGIN,
        origin_patient_id=_ORIGIN_PATIENT,
        viewing_clinic_id=viewing,
        revoked_at=revoked,
    )


def _call(db, *, user=None, caller_clinic=_VIEWING, patient=_ORIGIN_PATIENT):
    return get_cross_clinic_history(
        origin_patient_id=patient,
        db=db,
        current_user=user or _doctor(),
        caller_clinic_id=caller_clinic,
    )


def test_no_grant_is_forbidden():
    db = _session()
    with pytest.raises(HTTPException) as ei:
        _call(db)
    assert ei.value.status_code == 403


def test_revoked_grant_is_forbidden():
    db = _session()
    db.add(_grant(revoked=datetime.now(timezone.utc)))
    db.commit()
    with pytest.raises(HTTPException) as ei:
        _call(db)
    assert ei.value.status_code == 403


def test_grant_for_a_different_viewing_clinic_is_forbidden():
    db = _session()
    db.add(_grant(viewing=_OTHER))  # active, but binds a different viewing clinic
    db.commit()
    with pytest.raises(HTTPException) as ei:
        _call(db, caller_clinic=_VIEWING)
    assert ei.value.status_code == 403


def test_non_clinical_role_is_forbidden_even_with_active_grant():
    db = _session()
    db.add(_grant())  # active grant present
    db.commit()
    with pytest.raises(HTTPException) as ei:
        _call(db, user=SimpleNamespace(id=8, role="patient"))
    assert ei.value.status_code == 403
