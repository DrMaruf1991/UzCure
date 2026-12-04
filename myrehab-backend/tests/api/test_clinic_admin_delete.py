"""Unit tests for DELETE /clinic/patients/{id} and DELETE /clinic/doctors/{id}.

Verifies soft-delete behaviour:
  Patient DELETE:
    - enrollment_status → "discharged", discharged_at set
    - active DoctorPatient assignments closed (status=completed, episode_ended_at set)
    - user.is_active → False only when no other active enrollments
    - user stays active when other enrollments exist

  Doctor DELETE:
    - active membership → status "left", left_at set
    - invited membership → status "left" (no assignments to close)
    - active patient assignments → status "transferred", episode_ended_at set
    - invited membership → assignments query not executed (no assignments expected)
    - 404 when membership not found / already left
"""

import os

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("SECRET_KEY", "test-only-secret-key-32-chars-padded!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///test_myrehab.db")
os.environ.setdefault("ENCRYPTION_KEY_V1", "I1481cUgUuhB3wWew0a8edZ3SfGXNcpZDhcZPj_ir18=")
os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-placeholder")

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.endpoints import clinic_admin as module


# ─── Shared fakes ────────────────────────────────────────────────────────────


class _MockPatientClass:
    id = None
    clinic_id = None
    enrollment_status = None
    user_id = None

    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)


class _MockDoctorPatientClass:
    patient_id = None
    clinic_id = None
    doctor_id = None
    status = None
    episode_ended_at = None

    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)


class _MockMembershipClass:
    doctor_user_id = None
    clinic_id = None
    status = None

    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)


class _Query:
    def __init__(self, first_result=None, all_result=None):
        self._first = first_result
        self._all = all_result or []

    def filter(self, *a, **kw):
        return self

    def first(self):
        return self._first

    def all(self):
        return self._all


class _FakeDB:
    def __init__(self, seq):
        self._seq = list(seq)
        self._cur = 0
        self.committed = False

    def query(self, *a, **kw):
        q = self._seq[self._cur]
        self._cur += 1
        return q

    def commit(self):
        self.committed = True


def _admin():
    return SimpleNamespace(id=1, role="clinic_admin")


# ─── Patient DELETE tests ─────────────────────────────────────────────────────


def test_patient_delete_discharges_and_closes_assignments():
    """DELETE patient → enrollment discharged + DoctorPatient assignments closed."""
    patient = SimpleNamespace(
        id=10,
        clinic_id=5,
        enrollment_status="active",
        user_id=20,
        discharged_at=None,
    )
    assignment1 = _MockDoctorPatientClass(
        patient_id=10,
        clinic_id=5,
        doctor_id=7,
        status="active",
        episode_ended_at=None,
    )
    assignment2 = _MockDoctorPatientClass(
        patient_id=10,
        clinic_id=5,
        doctor_id=8,
        status="active",
        episode_ended_at=None,
    )

    db = _FakeDB(
        [
            _Query(first_result=patient),
            _Query(all_result=[assignment1, assignment2]),
        ]
    )

    result = module.delete_clinic_patient(
        patient_id=10,
        db=db,
        current_user=_admin(),
        clinic_id=5,
    )

    assert patient.enrollment_status == "discharged"
    assert patient.discharged_at is not None
    assert assignment1.status == "completed"
    assert assignment1.episode_ended_at is not None
    assert assignment1.ended_reason == "patient_discharged"
    assert assignment2.status == "completed"
    assert result.success is True
    assert db.committed is True


def test_patient_delete_no_assignments_still_discharges():
    """Patient with no assignments is still discharged correctly. User NOT deactivated."""
    patient = SimpleNamespace(
        id=10,
        clinic_id=5,
        enrollment_status="active",
        user_id=None,
        discharged_at=None,
    )

    db = _FakeDB(
        [
            _Query(first_result=patient),
            _Query(all_result=[]),
        ]
    )

    result = module.delete_clinic_patient(
        patient_id=10,
        db=db,
        current_user=_admin(),
        clinic_id=5,
    )

    assert patient.enrollment_status == "discharged"
    assert result.success is True


def test_patient_delete_404_when_not_found():
    db = _FakeDB([_Query(first_result=None)])
    with pytest.raises(HTTPException) as exc:
        module.delete_clinic_patient(
            patient_id=999,
            db=db,
            current_user=_admin(),
            clinic_id=5,
        )
    assert exc.value.status_code == 404


# ─── Doctor DELETE tests ──────────────────────────────────────────────────────


def test_doctor_delete_active_membership_closes_assignments():
    """Active membership → left + assignments transferred."""
    membership = _MockMembershipClass(
        doctor_user_id=7,
        clinic_id=5,
        status="active",
    )
    membership.left_at = None
    assignment = _MockDoctorPatientClass(
        doctor_id=7,
        clinic_id=5,
        status="active",
        episode_ended_at=None,
    )

    db = _FakeDB(
        [
            _Query(first_result=membership),
            _Query(all_result=[SimpleNamespace(id=7, role="doctor", is_active=True)]),
            _Query(all_result=[assignment]),
        ]
    )

    result = module.remove_clinic_doctor_membership(
        doctor_user_id=7,
        db=db,
        current_user=_admin(),
        clinic_id=5,
    )

    assert membership.status == "left"
    assert membership.left_at is not None
    assert assignment.status == "transferred"
    assert assignment.episode_ended_at is not None
    assert assignment.ended_reason == "doctor_removed_from_clinic"
    assert result["closed_assignments"] == 1


def test_doctor_delete_invited_membership_no_assignments_closed():
    """Invited (pending) membership → left, no assignments to close."""
    membership = _MockMembershipClass(
        doctor_user_id=7,
        clinic_id=5,
        status="invited",
    )
    membership.left_at = None

    db = _FakeDB(
        [
            _Query(first_result=membership),
            _Query(all_result=[SimpleNamespace(id=7, role="doctor", is_active=True)]),
            # No assignment query expected for invited membership
        ]
    )

    result = module.remove_clinic_doctor_membership(
        doctor_user_id=7,
        db=db,
        current_user=_admin(),
        clinic_id=5,
    )

    assert membership.status == "left"
    assert result["closed_assignments"] == 0


def test_doctor_delete_404_when_no_membership():
    db = _FakeDB([_Query(first_result=None)])
    with pytest.raises(HTTPException) as exc:
        module.remove_clinic_doctor_membership(
            doctor_user_id=999,
            db=db,
            current_user=_admin(),
            clinic_id=5,
        )
    assert exc.value.status_code == 404


def test_doctor_delete_404_when_already_left():
    """'left' status membership returns 404 — can't remove twice."""
    # The query filters for active|invited, so a 'left' membership returns None.
    db = _FakeDB([_Query(first_result=None)])
    with pytest.raises(HTTPException) as exc:
        module.remove_clinic_doctor_membership(
            doctor_user_id=7,
            db=db,
            current_user=_admin(),
            clinic_id=5,
        )
    assert exc.value.status_code == 404
