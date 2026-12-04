"""R2: app.services.current_plan answers "the patient's current plan" and nothing else.

Runs in the v2 tree and in the assembled backend (the module is v2's). The end-to-end
proof over the host services (Today, start/complete, delivery) is
tests/integration/test_a_superseded_plan_is_not_executable.py.
"""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.db.database import SessionLocal
from app.models.clinic import Clinic
from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan
from app.models.user import User
from app.services.current_plan import (
    EXECUTABLE_PLAN_STATUSES,
    current_executable_plan,
    current_plan_clause,
    current_plans,
    is_current_executable,
)

_CID, _UID, _PID = 95081, 95081, 95081


@pytest.fixture
def db():
    s = SessionLocal()
    s.add(Clinic(id=_CID, name="R2 authority", slug="r2-authority"))
    s.add(User(id=_UID, role="patient", is_active=True, phone_verified=True))
    s.flush()
    s.add(Patient(id=_PID, clinic_id=_CID, user_id=_UID))
    s.commit()
    try:
        yield s
    finally:
        s.rollback()
        s.query(RehabPlan).filter(RehabPlan.patient_id == _PID).delete(synchronize_session=False)
        s.query(Patient).filter(Patient.id == _PID).delete()
        s.query(User).filter(User.id == _UID).delete()
        s.query(Clinic).filter(Clinic.id == _CID).delete()
        s.commit()
        s.close()


def _plan(db, status, *, current, approved=True):
    plan = RehabPlan(
        clinic_id=_CID,
        patient_id=_PID,
        diagnosis="knee",
        status=status,
        is_approved=approved,
        is_current_version=current,
        approved_at=datetime.now(timezone.utc),
    )
    db.add(plan)
    db.commit()
    return plan


def test_the_executable_statuses_are_the_lifecycles():
    assert EXECUTABLE_PLAN_STATUSES == ("active", "delivered")


def test_a_replaced_active_plan_is_never_the_current_plan(db):
    replaced = _plan(db, "active", current=False)
    revision = _plan(db, "delivered", current=True)
    assert current_executable_plan(db, patient_id=_PID).id == revision.id
    assert current_executable_plan(db, patient_id=_PID, clinic_id=_CID).id == revision.id
    assert current_plans(db, patient_id=_PID, statuses=("active",)).all() == []
    assert is_current_executable(replaced) is False
    assert is_current_executable(revision) is True


def test_unapproved_or_non_executable_current_plans_are_not_performed(db):
    unapproved = _plan(db, "active", current=True, approved=False)
    assert current_executable_plan(db, patient_id=_PID) is None
    # A selector that never applied approval keeps that, and still gets the current-version half.
    assert [p.id for p in current_plans(db, patient_id=_PID, require_approval=False)] == [unapproved.id]
    assert is_current_executable(unapproved, require_approval=False) is True
    assert is_current_executable(SimpleNamespace(status="paused", is_current_version=True, is_approved=True)) is False
    assert is_current_executable(SimpleNamespace(status="active", is_current_version=None, is_approved=True)) is False
    assert is_current_executable(None) is False


def test_a_caller_narrows_the_statuses_but_never_drops_current_and_approved():
    sql = str(current_plan_clause(("active",)).compile(compile_kwargs={"literal_binds": True}))
    assert "is_current_version IS true" in sql and "is_approved IS true" in sql and "'active'" in sql
    loose = str(current_plan_clause(("active",), require_approval=False).compile(compile_kwargs={"literal_binds": True}))
    assert "is_current_version IS true" in loose and "is_approved" not in loose
    with pytest.raises(ValueError):
        current_plan_clause(())
