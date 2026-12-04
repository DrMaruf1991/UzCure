"""Regression guard: Patient/User construction contract.

Patient identity PHI (name, phone) lives on the User row, and the doctor link
is modeled by DoctorPatient — Patient has NO name/phone/doctor_id columns.
Likewise User has no clinic_id/active_clinic_id (clinic binding is via
DoctorClinicMembership / Patient enrolment).

Two production endpoints once constructed these models with non-existent
columns and 500'd as a result:
  * auth.register_verify  -> Patient(name=, phone=)
  * invites.accept_invite -> User(clinic_id=, active_clinic_id=) and
                             Patient(doctor_id=, name=, phone=)

These tests pin the contract so the bug class cannot silently return.
"""

import pytest

from app.models.patient import Patient
from app.models.user import User


def test_patient_constructs_with_supported_columns_only():
    # The exact kwargs the registration / invite-accept paths use now.
    p = Patient(user_id=1, clinic_id=1, enrollment_status="active", diagnosis="x")
    assert p.user_id == 1
    assert p.clinic_id == 1
    assert p.enrollment_status == "active"


@pytest.mark.parametrize("bad_kwarg", ["name", "phone", "doctor_id"])
def test_patient_rejects_phi_and_doctor_columns(bad_kwarg):
    # name/phone are PHI on User; doctor link is DoctorPatient. Passing them is a bug.
    with pytest.raises(TypeError):
        Patient(user_id=1, clinic_id=1, **{bad_kwarg: "value"})


def test_user_constructs_with_supported_columns_only():
    u = User(
        full_name="Test",
        phone="+998901234502",
        role="patient",
        hashed_password="x",
        is_active=True,
        phone_verified=True,
    )
    assert u.role == "patient"
    # phone setter populates the searchable hash the login path looks up by.
    assert u.phone_hash


@pytest.mark.parametrize("bad_kwarg", ["clinic_id", "active_clinic_id"])
def test_user_rejects_nonexistent_clinic_columns(bad_kwarg):
    with pytest.raises(TypeError):
        User(role="patient", hashed_password="x", **{bad_kwarg: 1})
