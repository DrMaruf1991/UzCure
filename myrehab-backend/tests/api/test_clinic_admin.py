"""
Clinic Admin endpoint tests.
Tests clinic admin panel endpoints for managing patients and assignments.
"""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from unittest.mock import MagicMock

from fastapi import HTTPException

from app.api.endpoints import clinic_admin
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.doctor_patient import DoctorPatient
from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan
from app.models.user import User
from app.schemas.clinic_admin import (
    ClinicDoctorCreate,
    ClinicPatientCreate,
    PatientAssignRequest,
    PatientUnassignRequest,
)


class _FakeQuery:
    """Mock SQLAlchemy query object."""

    def __init__(self, result=None):
        self._result = result if result is not None else []

    def filter(self, *args, **kwargs):
        return self

    def join(self, *args, **kwargs):
        return self

    def outerjoin(self, *args, **kwargs):
        return self

    def options(self, *args, **kwargs):
        return self

    def distinct(self):
        return self

    def first(self):
        return self._result[0] if self._result else None

    def all(self):
        return self._result

    def count(self):
        return len(self._result)

    def order_by(self, *args):
        return self

    def offset(self, n):
        return self

    def limit(self, n):
        return self

    def subquery(self):
        return self

    def update(self, *args, **kwargs):
        return 0


class _FakeDB:
    """Mock database session."""

    def __init__(self, query_results=None):
        self._query_results = query_results or {}
        self._added = []
        self._committed = False

    def query(self, model):
        return self._query_results.get(model, _FakeQuery())

    def add(self, obj):
        self._added.append(obj)

    def flush(self):
        # Assign IDs to new objects
        for i, obj in enumerate(self._added):
            if not hasattr(obj, "id") or obj.id is None:
                obj.id = 100 + i

    def commit(self):
        self._committed = True

    def refresh(self, obj):
        pass

    def execute(self, *a, **kw):
        # lock_doctor_row's SELECT ... FOR UPDATE; this fake has no rows to lock.
        return None


def _make_user(id=1, role="clinic_admin", full_name="Test Admin", phone="+998901234567"):
    return SimpleNamespace(
        id=id,
        role=role,
        full_name=full_name,
        phone=phone,
        is_active=True,
        created_at=datetime.now(timezone.utc),
    )


def _make_patient(id=1, clinic_id=1, user_id=1, name="Test Patient", phone="+998901111111"):
    return SimpleNamespace(
        id=id,
        clinic_id=clinic_id,
        user_id=user_id,
        name=name,
        phone=phone,
        diagnosis="Test diagnosis",
        enrollment_status="active",
        enrolled_at=datetime.now(timezone.utc),
    )


def _make_doctor(id=1, user_id=2, specialty="Rehab"):
    return SimpleNamespace(
        id=id,
        user_id=user_id,
        specialty=specialty,
        is_verified=True,
    )


def _make_membership(id=1, doctor_user_id=2, clinic_id=1, status="active"):
    return SimpleNamespace(
        id=id,
        doctor_user_id=doctor_user_id,
        clinic_id=clinic_id,
        status=status,
        left_at=None,
        created_at=datetime.now(timezone.utc),
    )


def _make_assignment(id=1, patient_id=1, doctor_id=2, clinic_id=1, status="active"):
    return SimpleNamespace(
        id=id,
        patient_id=patient_id,
        doctor_id=doctor_id,
        clinic_id=clinic_id,
        status=status,
        episode_ended_at=None,
        ended_reason=None,
    )


@pytest.fixture(autouse=True)
def _mock_enqueue_sms(monkeypatch):
    """Prevent real SMS enqueue calls in all clinic_admin tests."""
    monkeypatch.setattr(clinic_admin, "enqueue_sms", MagicMock())


# ============================================================================
# LIST PATIENTS TESTS
# ============================================================================


def test_list_clinic_patients_empty():
    """Test listing patients when none exist."""
    db = _FakeDB(
        {
            Patient: _FakeQuery([]),
            DoctorPatient: _FakeQuery([]),
        }
    )
    user = _make_user()

    result = clinic_admin.list_clinic_patients(
        page=1,
        per_page=20,
        search=None,
        assigned=None,
        db=db,
        current_user=user,
        clinic_id=1,
    )

    assert result.total == 0
    assert result.patients == []
    assert result.page == 1


def test_list_clinic_patients_with_results():
    """Test listing patients with results."""
    patient = _make_patient()
    patient_user = _make_user(id=1, role="patient", full_name="Patient Name")

    db = _FakeDB(
        {
            Patient: _FakeQuery([patient]),
            User: _FakeQuery([patient_user]),
            DoctorPatient: _FakeQuery([]),
            RehabPlan: _FakeQuery([]),
        }
    )
    user = _make_user()

    result = clinic_admin.list_clinic_patients(
        page=1,
        per_page=20,
        search=None,
        assigned=None,
        db=db,
        current_user=user,
        clinic_id=1,
    )

    assert result.total == 1
    assert len(result.patients) == 1


# ============================================================================
# CREATE PATIENT TESTS
# ============================================================================


def test_create_clinic_patient_success():
    """Test creating a new patient."""
    db = _FakeDB(
        {
            User: _FakeQuery([]),  # No existing user
            Doctor: _FakeQuery([]),
            DoctorPatient: _FakeQuery([]),
            RehabPlan: _FakeQuery([]),
        }
    )
    user = _make_user()

    patient_data = ClinicPatientCreate(
        full_name="New Patient",
        phone="+998909999999",
        diagnosis="Back pain",
    )

    clinic_admin.create_clinic_patient(
        patient_data=patient_data,
        db=db,
        current_user=user,
        clinic_id=1,
    )

    created_users = [obj for obj in db._added if isinstance(obj, User)]
    assert created_users, "Expected a new User to be created"
    assert created_users[0].full_name == "New Patient"
    assert db._committed


def test_create_clinic_patient_with_doctor_assignment():
    """Test creating patient with immediate doctor assignment."""
    membership = _make_membership(doctor_user_id=2, clinic_id=1)

    db = _FakeDB(
        {
            User: _FakeQuery([]),
            DoctorClinicMembership: _FakeQuery([membership]),
            DoctorPatient: _FakeQuery([]),
            RehabPlan: _FakeQuery([]),
        }
    )
    user = _make_user()

    patient_data = ClinicPatientCreate(
        full_name="New Patient",
        phone="+998909999999",
        doctor_id=2,
    )

    clinic_admin.create_clinic_patient(
        patient_data=patient_data,
        db=db,
        current_user=user,
        clinic_id=1,
    )

    # Check that assignment was created
    # Note: In mock, we don't actually create DoctorPatient instance
    assert db._committed


# ============================================================================
# CREATE DOCTOR TESTS
# ============================================================================


def test_create_clinic_doctor_success():
    """New phone → doctor account created, invited membership, SMS dispatched."""
    db = _FakeDB(
        {
            User: _FakeQuery([]),
        }
    )
    user = _make_user()

    doctor_data = ClinicDoctorCreate(
        full_name="Dr. New",
        phone="+998901234567",
        specialty="Neurology",
    )

    result = clinic_admin.create_clinic_doctor(
        doctor_data=doctor_data,
        db=db,
        current_user=user,
        clinic_id=1,
    )

    assert result.full_name == "Dr. New"
    assert result.specialty == "neurology"  # canonical vocabulary, not free text
    assert result.is_verified is False  # verification is a separate admin step
    assert result.patient_count == 0
    assert result.action == "created"
    assert result.sms_dispatched is True
    assert db._committed
    assert any(isinstance(obj, Doctor) for obj in db._added)
    assert any(isinstance(obj, DoctorClinicMembership) for obj in db._added)
    memberships = [o for o in db._added if isinstance(o, DoctorClinicMembership)]
    assert memberships[0].status == "invited"  # always invited, never immediately active


def test_create_clinic_doctor_phone_conflict_non_doctor():
    """Phone already registered to a non-doctor role → 409."""
    existing_patient = _make_user(id=99, role="patient", phone="+998901234567")
    db = _FakeDB(
        {
            User: _FakeQuery([existing_patient]),
        }
    )
    user = _make_user()

    doctor_data = ClinicDoctorCreate(
        full_name="Dr. Conflict",
        phone="+998901234567",
        specialty="Cardiology",
    )

    with pytest.raises(HTTPException) as exc:
        clinic_admin.create_clinic_doctor(
            doctor_data=doctor_data,
            db=db,
            current_user=user,
            clinic_id=1,
        )

    assert exc.value.status_code == 409
    assert "non-doctor" in exc.value.detail.lower()


def test_create_clinic_doctor_rejects_existing_system_admin_role():
    """A system admin account cannot silently become a treating doctor."""
    existing_admin = _make_user(id=99, role="admin", phone="+998901234567")
    existing_admin.hashed_password = "$2b$12$existing"
    db = _FakeDB({User: _FakeQuery([existing_admin])})

    with pytest.raises(HTTPException) as exc:
        clinic_admin.create_clinic_doctor(
            doctor_data=ClinicDoctorCreate(
                full_name="System Admin",
                phone="+998901234567",
                specialty="Cardiology",
            ),
            db=db,
            current_user=_make_user(),
            clinic_id=1,
        )

    assert exc.value.status_code == 409
    assert "non-doctor" in exc.value.detail.lower()


# ============================================================================
# REMOVE DOCTOR MEMBERSHIP TESTS
# ============================================================================


def test_remove_clinic_doctor_membership_success():
    """Test removing doctor from current clinic."""
    membership = _make_membership(doctor_user_id=2, clinic_id=1, status="active")
    assignment = _make_assignment(doctor_id=2, clinic_id=1, status="active")
    db = _FakeDB(
        {
            DoctorClinicMembership: _FakeQuery([membership]),
            DoctorPatient: _FakeQuery([assignment]),
            User: _FakeQuery([_make_user(id=2, role="doctor")]),
        }
    )
    user = _make_user()

    result = clinic_admin.remove_clinic_doctor_membership(
        doctor_user_id=2,
        db=db,
        current_user=user,
        clinic_id=1,
    )

    assert result["status"] == "doctor_detached"
    assert result["closed_assignments"] == 1
    assert membership.status == "left"
    assert membership.left_at is not None
    assert assignment.status == "transferred"
    assert assignment.ended_reason == "doctor_removed_from_clinic"
    assert db._committed


def test_remove_clinic_doctor_membership_not_found():
    """Test removing doctor membership that doesn't exist."""
    db = _FakeDB(
        {
            DoctorClinicMembership: _FakeQuery([]),
        }
    )
    user = _make_user()

    with pytest.raises(HTTPException) as exc:
        clinic_admin.remove_clinic_doctor_membership(
            doctor_user_id=999,
            db=db,
            current_user=user,
            clinic_id=1,
        )

    assert exc.value.status_code == 404
    assert "membership" in exc.value.detail.lower()


def test_remove_clinic_doctor_rejects_non_doctor_staff_membership():
    membership = _make_membership(doctor_user_id=3, clinic_id=1, status="active")
    staff_user = _make_user(id=3, role="clinic_admin")
    db = _FakeDB(
        {
            DoctorClinicMembership: _FakeQuery([membership]),
            User: _FakeQuery([staff_user]),
        }
    )

    with pytest.raises(HTTPException) as exc:
        clinic_admin.remove_clinic_doctor_membership(
            doctor_user_id=3,
            db=db,
            current_user=_make_user(),
            clinic_id=1,
        )

    assert exc.value.status_code == 404
    assert membership.status == "active"


# ============================================================================
# ASSIGN/UNASSIGN TESTS
# ============================================================================


def test_assign_patient_to_doctor_success():
    """Test assigning a patient to a doctor."""
    patient = _make_patient()
    membership = _make_membership(doctor_user_id=2, clinic_id=1)
    doctor_user = _make_user(id=2, role="doctor", full_name="Dr. Smith")

    db = _FakeDB(
        {
            Patient: _FakeQuery([patient]),
            DoctorClinicMembership: _FakeQuery([membership]),
            User: _FakeQuery([doctor_user]),
            Doctor: _FakeQuery([_make_doctor(user_id=2)]),  # verified profile
            DoctorPatient: _FakeQuery([]),  # No existing assignment
        }
    )
    user = _make_user()

    assign_data = PatientAssignRequest(doctor_id=2)

    result = clinic_admin.assign_patient_to_doctor(
        patient_id=1,
        assign_data=assign_data,
        db=db,
        current_user=user,
        clinic_id=1,
    )

    assert result.success
    assert result.patient_id == 1
    assert result.doctor_id == 2
    assert "Dr. Smith" in result.message


def test_assign_patient_not_found():
    """Test assigning when patient doesn't exist."""
    db = _FakeDB(
        {
            Patient: _FakeQuery([]),  # No patient
        }
    )
    user = _make_user()

    assign_data = PatientAssignRequest(doctor_id=2)

    with pytest.raises(HTTPException) as exc:
        clinic_admin.assign_patient_to_doctor(
            patient_id=999,
            assign_data=assign_data,
            db=db,
            current_user=user,
            clinic_id=1,
        )

    assert exc.value.status_code == 404
    assert "Patient not found" in exc.value.detail


def test_assign_doctor_not_found():
    """Test assigning when doctor doesn't exist in clinic."""
    patient = _make_patient()

    db = _FakeDB(
        {
            Patient: _FakeQuery([patient]),
            DoctorClinicMembership: _FakeQuery([]),  # No doctor membership
        }
    )
    user = _make_user()

    assign_data = PatientAssignRequest(doctor_id=999)

    with pytest.raises(HTTPException) as exc:
        clinic_admin.assign_patient_to_doctor(
            patient_id=1,
            assign_data=assign_data,
            db=db,
            current_user=user,
            clinic_id=1,
        )

    assert exc.value.status_code == 404
    assert "Doctor not found" in exc.value.detail


def test_assign_rejects_active_clinic_membership_for_non_doctor_role():
    """A staff membership must never make an admin/nurse assignable as a doctor."""
    patient = _make_patient()
    membership = _make_membership(doctor_user_id=3, clinic_id=1)
    clinic_admin_user = _make_user(
        id=3,
        role="clinic_admin",
        full_name="Not a Doctor",
    )
    db = _FakeDB(
        {
            Patient: _FakeQuery([patient]),
            DoctorClinicMembership: _FakeQuery([membership]),
            User: _FakeQuery([clinic_admin_user]),
        }
    )

    with pytest.raises(HTTPException) as exc:
        clinic_admin.assign_patient_to_doctor(
            patient_id=1,
            assign_data=PatientAssignRequest(doctor_id=3),
            db=db,
            current_user=_make_user(),
            clinic_id=1,
        )

    assert exc.value.status_code == 404
    assert "Doctor not found" in exc.value.detail


def test_unassign_patient_success():
    """Test unassigning a patient from doctor."""
    patient = _make_patient()
    assignment = _make_assignment()

    db = _FakeDB(
        {
            Patient: _FakeQuery([patient]),
            DoctorPatient: _FakeQuery([assignment]),
        }
    )
    user = _make_user()

    unassign_data = PatientUnassignRequest(reason="completed treatment")

    result = clinic_admin.unassign_patient_from_doctor(
        patient_id=1,
        unassign_data=unassign_data,
        db=db,
        current_user=user,
        clinic_id=1,
    )

    assert result.success
    assert assignment.status == "completed"
    assert db._committed


def test_unassign_no_active_assignment():
    """Test unassigning when no active assignment exists."""
    patient = _make_patient()
    db = _FakeDB(
        {
            Patient: _FakeQuery([patient]),
            DoctorPatient: _FakeQuery([]),  # No assignment
        }
    )
    user = _make_user()

    unassign_data = PatientUnassignRequest()

    with pytest.raises(HTTPException) as exc:
        clinic_admin.unassign_patient_from_doctor(
            patient_id=1,
            unassign_data=unassign_data,
            db=db,
            current_user=user,
            clinic_id=1,
        )

    assert exc.value.status_code == 404
    assert "No active assignment" in exc.value.detail


# ============================================================================
# LIST DOCTORS TESTS
# ============================================================================


def test_list_clinic_doctors_success():
    """Test listing clinic doctors."""
    doctor = _make_doctor()
    membership = _make_membership(doctor_user_id=2, clinic_id=1)
    doctor_user = _make_user(id=2, role="doctor", full_name="Dr. Smith")

    db = _FakeDB(
        {
            DoctorClinicMembership: _FakeQuery([membership]),
            Doctor: _FakeQuery([doctor]),
            User: _FakeQuery([doctor_user]),
            DoctorPatient: _FakeQuery([]),
            RehabPlan: _FakeQuery([]),
        }
    )
    user = _make_user()

    result = clinic_admin.list_clinic_doctors(
        db=db,
        current_user=user,
        clinic_id=1,
    )

    assert result.total == 1
    assert len(result.doctors) == 1
    assert result.doctors[0].specialty == "Rehab"


# invite_doctor_to_clinic endpoint was removed — merged into create_clinic_doctor.
# The following tests cover the equivalent behaviour via create_clinic_doctor.


def test_list_clinic_doctors_excludes_non_doctor_staff_memberships():
    """The clinic membership table also scopes staff; only doctors belong here."""
    doctor = _make_doctor(id=7, user_id=2, specialty="Rehab")
    doctor_membership = _make_membership(id=1, doctor_user_id=2, clinic_id=1)
    admin_membership = _make_membership(id=2, doctor_user_id=3, clinic_id=1)
    nurse_membership = _make_membership(id=3, doctor_user_id=4, clinic_id=1)
    doctor_user = _make_user(id=2, role="doctor", full_name="Real Doctor")
    clinic_admin_user = _make_user(id=3, role="clinic_admin", full_name="Clinic Admin")
    nurse_user = _make_user(id=4, role="nurse", full_name="Patronage Nurse")

    db = _FakeDB(
        {
            DoctorClinicMembership: _FakeQuery(
                [doctor_membership, admin_membership, nurse_membership]
            ),
            Doctor: _FakeQuery([doctor]),
            User: _FakeQuery([doctor_user, clinic_admin_user, nurse_user]),
            DoctorPatient: _FakeQuery([]),
            RehabPlan: _FakeQuery([]),
        }
    )

    result = clinic_admin.list_clinic_doctors(
        db=db,
        current_user=_make_user(),
        clinic_id=1,
    )

    assert result.total == 1
    assert [item.user_id for item in result.doctors] == [2]


def test_create_clinic_doctor_reopens_rejected_membership():
    """Existing doctor with rejected membership → reopened as invited."""
    existing_user = _make_user(id=2, role="doctor", full_name="Dr. Reopen")
    existing_user.hashed_password = "$2b$12$realpassword"
    existing_user.phone_verified = True
    doctor_profile = _make_doctor(id=2, user_id=2, specialty="Rehab")
    left_membership = _make_membership(id=8, doctor_user_id=2, clinic_id=1, status="rejected")
    left_membership.initiated_by = "admin"
    left_membership.title = "Dr"
    left_membership.employment_type = "employee"
    left_membership.invited_by_user_id = None
    left_membership.joined_at = None
    left_membership.left_at = None

    db = _FakeDB(
        {
            User: _FakeQuery([existing_user]),
            Doctor: _FakeQuery([doctor_profile]),
            DoctorClinicMembership: _FakeQuery([left_membership]),
        }
    )
    admin_user = _make_user(id=1, role="clinic_admin")

    result = clinic_admin.create_clinic_doctor(
        doctor_data=ClinicDoctorCreate(full_name="Dr. Reopen", phone="+998901234567"),
        db=db,
        current_user=admin_user,
        clinic_id=1,
    )

    assert result.action == "reopened"
    assert left_membership.status == "invited"
    assert left_membership.initiated_by == "admin"
    assert left_membership.invited_by_user_id == admin_user.id
    assert left_membership.left_at is None
    assert db._committed


def test_create_clinic_doctor_conflict_already_active():
    """Existing doctor already active → 409."""
    existing_user = _make_user(id=2, role="doctor", full_name="Dr. Active")
    existing_user.hashed_password = "$2b$12$realpassword"
    existing_user.phone_verified = True
    doctor_profile = _make_doctor(id=2, user_id=2, specialty="Cardio")
    active_membership = _make_membership(id=9, doctor_user_id=2, clinic_id=1, status="active")
    active_membership.initiated_by = "admin"

    db = _FakeDB(
        {
            User: _FakeQuery([existing_user]),
            Doctor: _FakeQuery([doctor_profile]),
            DoctorClinicMembership: _FakeQuery([active_membership]),
        }
    )

    with pytest.raises(HTTPException) as exc:
        clinic_admin.create_clinic_doctor(
            doctor_data=ClinicDoctorCreate(full_name="Dr. Active", phone="+998901234567"),
            db=db,
            current_user=_make_user(id=1, role="clinic_admin"),
            clinic_id=1,
        )

    assert exc.value.status_code == 409
    assert "already an active member" in str(exc.value.detail)


def test_create_clinic_doctor_conflict_already_invited():
    """Existing doctor already has pending invitation → 409."""
    existing_user = _make_user(id=2, role="doctor", full_name="Dr. Pending")
    existing_user.hashed_password = "$2b$12$realpassword"
    existing_user.phone_verified = True
    doctor_profile = _make_doctor(id=2, user_id=2, specialty="OB")
    invited_membership = _make_membership(id=10, doctor_user_id=2, clinic_id=1, status="invited")
    invited_membership.initiated_by = "admin"

    db = _FakeDB(
        {
            User: _FakeQuery([existing_user]),
            Doctor: _FakeQuery([doctor_profile]),
            DoctorClinicMembership: _FakeQuery([invited_membership]),
        }
    )

    with pytest.raises(HTTPException) as exc:
        clinic_admin.create_clinic_doctor(
            doctor_data=ClinicDoctorCreate(full_name="Dr. Pending", phone="+998901234567"),
            db=db,
            current_user=_make_user(id=1, role="clinic_admin"),
            clinic_id=1,
        )

    assert exc.value.status_code == 409
    assert "pending invitation" in str(exc.value.detail)


# ============================================================================
# STATS TESTS
# ============================================================================


def test_get_clinic_stats_success():
    """Test getting clinic statistics."""
    db = _FakeDB(
        {
            Patient: _FakeQuery([_make_patient()]),
            DoctorClinicMembership: _FakeQuery([_make_membership()]),
            User: _FakeQuery([_make_user(id=2, role="doctor")]),
            Doctor: _FakeQuery([]),
            RehabPlan: _FakeQuery([]),
            DoctorPatient: _FakeQuery([]),
        }
    )
    user = _make_user()

    result = clinic_admin.get_clinic_stats(
        db=db,
        current_user=user,
        clinic_id=1,
    )

    assert result.total_patients == 1
    assert result.total_doctors == 1
    assert result.active_plans == 0


def test_clinic_stats_count_only_active_doctor_role_memberships():
    doctor_membership = _make_membership(id=1, doctor_user_id=2)
    admin_membership = _make_membership(id=2, doctor_user_id=3)
    nurse_membership = _make_membership(id=3, doctor_user_id=4)
    doctor_user = _make_user(id=2, role="doctor")
    admin_user = _make_user(id=3, role="clinic_admin")
    nurse_user = _make_user(id=4, role="nurse")
    db = _FakeDB(
        {
            Patient: _FakeQuery([]),
            DoctorClinicMembership: _FakeQuery(
                [doctor_membership, admin_membership, nurse_membership]
            ),
            User: _FakeQuery([doctor_user, admin_user, nurse_user]),
            Doctor: _FakeQuery([]),
            RehabPlan: _FakeQuery([]),
            DoctorPatient: _FakeQuery([]),
        }
    )

    result = clinic_admin.get_clinic_stats(
        db=db,
        current_user=_make_user(),
        clinic_id=1,
    )

    assert result.total_doctors == 1


# ============================================================================
# DOCTOR VERIFICATION TESTS
# ============================================================================


def test_clinic_admin_verify_doctor_success():
    """Test clinic admin successfully verifies a doctor in their clinic."""
    clinic_id = 1
    doctor_user_id = 100
    admin_user = _make_user(id=1, role="clinic_admin")
    doctor_user = _make_user(id=doctor_user_id, role="doctor", full_name="Dr. Smith")

    # Active membership exists
    membership = SimpleNamespace(
        id=1, doctor_user_id=doctor_user_id, clinic_id=clinic_id, status="active"
    )

    # Doctor profile exists but not verified
    doctor_profile = SimpleNamespace(
        id=1,
        user_id=doctor_user_id,
        is_verified=False,
        verified_at=None,
        verified_by_user_id=None,
        specialty_status="unconfirmed",
    )

    db = _FakeDB(
        {
            User: _FakeQuery([doctor_user]),
            DoctorClinicMembership: _FakeQuery([membership]),
            Doctor: _FakeQuery([doctor_profile]),
        }
    )

    from app.schemas.clinic_admin import DoctorVerificationRequest

    request = DoctorVerificationRequest(
        approve=True, license_number="TEST-1", notes="Verified credentials"
    )

    result = clinic_admin.verify_doctor_in_clinic(
        doctor_user_id=doctor_user_id,
        request=request,
        db=db,
        current_user=admin_user,
        clinic_id=clinic_id,
    )

    # Verify response
    assert result.status == "approved"
    assert result.doctor_user_id == doctor_user_id
    assert result.is_verified == True
    assert result.verified_at is not None
    assert result.verified_by == admin_user.id


def test_clinic_admin_verify_doctor_without_membership_is_not_found():
    """Doctor is a platform-wide profile: without a membership in this clinic,
    a clinic admin must not be able to verify (or un-verify) them."""
    clinic_id = 1
    doctor_user_id = 100
    admin_user = _make_user(id=1, role="clinic_admin")
    doctor_user = _make_user(id=doctor_user_id, role="doctor")

    doctor_profile = SimpleNamespace(
        id=1,
        user_id=doctor_user_id,
        is_verified=False,
        verified_at=None,
        verified_by_user_id=None,
    )

    db = _FakeDB(
        {
            User: _FakeQuery([doctor_user]),
            DoctorClinicMembership: _FakeQuery([]),  # Membership intentionally absent
            Doctor: _FakeQuery([doctor_profile]),
        }
    )

    from app.schemas.clinic_admin import DoctorVerificationRequest

    with pytest.raises(HTTPException) as exc:
        clinic_admin.verify_doctor_in_clinic(
            doctor_user_id=doctor_user_id,
            request=DoctorVerificationRequest(approve=True, license_number="TEST-1"),
            db=db,
            current_user=admin_user,
            clinic_id=clinic_id,
        )

    assert exc.value.status_code == 404
    assert doctor_profile.is_verified is False


def test_clinic_admin_verify_doctor_rejection():
    """Test clinic admin rejects doctor verification."""
    clinic_id = 1
    doctor_user_id = 100
    admin_user = _make_user(id=1, role="clinic_admin")
    doctor_user = _make_user(id=doctor_user_id, role="doctor")

    membership = SimpleNamespace(
        id=1, doctor_user_id=doctor_user_id, clinic_id=clinic_id, status="active"
    )

    doctor_profile = SimpleNamespace(
        id=1,
        user_id=doctor_user_id,
        is_verified=True,  # Previously verified
        verified_at=datetime.now(timezone.utc),
        verified_by_user_id=999,
    )

    db = _FakeDB(
        {
            User: _FakeQuery([doctor_user]),
            DoctorClinicMembership: _FakeQuery([membership]),
            Doctor: _FakeQuery([doctor_profile]),
        }
    )

    from app.schemas.clinic_admin import DoctorVerificationRequest

    request = DoctorVerificationRequest(approve=False, notes="Invalid credentials")

    result = clinic_admin.verify_doctor_in_clinic(
        doctor_user_id=doctor_user_id,
        request=request,
        db=db,
        current_user=admin_user,
        clinic_id=clinic_id,
    )

    assert result.status == "rejected"
    assert result.is_verified == False
    assert result.verified_at is None
    assert result.verified_by is None


def test_clinic_admin_verify_rejects_system_admin_account():
    system_admin = _make_user(id=100, role="admin")
    db = _FakeDB({User: _FakeQuery([system_admin])})

    from app.schemas.clinic_admin import DoctorVerificationRequest

    with pytest.raises(HTTPException) as exc:
        clinic_admin.verify_doctor_in_clinic(
            doctor_user_id=100,
            request=DoctorVerificationRequest(approve=True, license_number="TEST-1"),
            db=db,
            current_user=_make_user(),
            clinic_id=1,
        )

    assert exc.value.status_code == 404


# ============================================================================
# AUTO-VERIFY ON APPROVAL TEST
# ============================================================================


def test_approve_join_request_leaves_verification_to_the_verify_step():
    """Test that approving a join request does not verify the doctor."""
    clinic_id = 1
    membership_id = 10
    doctor_user_id = 100
    admin_user = _make_user(id=1, role="clinic_admin")
    doctor_user = _make_user(id=doctor_user_id, role="doctor")

    # Invited membership
    membership = SimpleNamespace(
        id=membership_id,
        doctor_user_id=doctor_user_id,
        clinic_id=clinic_id,
        status="invited",
        initiated_by="doctor",
        title=None,
        employment_type="employee",
        joined_at=None,
        created_at=datetime.now(timezone.utc),
    )

    # Unverified doctor profile
    doctor_profile = SimpleNamespace(
        id=1,
        user_id=doctor_user_id,
        is_verified=False,
        verified_at=None,
        verified_by_user_id=None,
        specialty="Physiotherapy",
        specialty_status="unconfirmed",
    )

    clinic = SimpleNamespace(id=clinic_id, name="Test Clinic", max_doctors=50)

    db = _FakeDB(
        {
            User: _FakeQuery([doctor_user]),
            DoctorClinicMembership: _FakeQuery([membership]),
            Doctor: _FakeQuery([doctor_profile]),
            Clinic: _FakeQuery([clinic]),
        }
    )

    from app.schemas.clinic_admin import JoinRequestApprovalRequest

    request = JoinRequestApprovalRequest(title="Physiotherapist", employment_type="employee")

    result = clinic_admin.approve_join_request(
        membership_id=membership_id,
        request=request,
        db=db,
        current_user=admin_user,
        clinic_id=clinic_id,
    )

    # Verify membership approved
    assert result.status == "active"
    assert result.doctor_user_id == doctor_user_id
    assert result.direction == "outgoing"
    assert result.action == "approved"
    assert result.message == "Join request approved successfully"

    # Accepting a membership is not a credential check (admin-hierarchy D1).
    assert doctor_profile.is_verified is False
    assert doctor_profile.verified_at is None
    assert doctor_profile.verified_by_user_id is None


def test_approve_join_request_rejects_non_doctor_membership():
    membership = SimpleNamespace(
        id=10,
        doctor_user_id=3,
        clinic_id=1,
        status="invited",
        initiated_by="doctor",
        title=None,
        employment_type="employee",
        joined_at=None,
        created_at=datetime.now(timezone.utc),
    )
    staff_user = _make_user(id=3, role="nurse")
    db = _FakeDB(
        {
            DoctorClinicMembership: _FakeQuery([membership]),
            User: _FakeQuery([staff_user]),
        }
    )

    from app.schemas.clinic_admin import JoinRequestApprovalRequest

    with pytest.raises(HTTPException) as exc:
        clinic_admin.approve_join_request(
            membership_id=10,
            request=JoinRequestApprovalRequest(),
            db=db,
            current_user=_make_user(),
            clinic_id=1,
        )

    assert exc.value.status_code == 404
    assert membership.status == "invited"


def test_delete_clinic_patient_soft_delete_keeps_record():
    """Clinic admin discharges patient — enrollment ended, user NOT deactivated."""
    patient = _make_patient(id=5, clinic_id=1, user_id=22)
    linked_user = _make_user(id=22, role="patient")

    db = _FakeDB(
        {
            Patient: _FakeQuery([patient]),
            DoctorPatient: _FakeQuery([]),  # no active assignments
            User: _FakeQuery([linked_user]),
        }
    )
    admin_user = _make_user(id=1, role="clinic_admin")

    result = clinic_admin.delete_clinic_patient(
        patient_id=5,
        db=db,
        current_user=admin_user,
        clinic_id=1,
    )

    assert result.success is True
    assert patient.enrollment_status == "discharged"
    assert patient.discharged_at is not None
    assert linked_user.is_active is True  # clinic admin cannot deactivate users
    assert db._committed is True


def test_get_clinic_doctor_detail_returns_membership_scoped_data():
    membership = SimpleNamespace(
        id=1,
        doctor_user_id=2,
        clinic_id=1,
        status="active",
        title="Consultant",
        employment_type="employee",
    )
    doctor_user = _make_user(id=2, role="doctor", full_name="Dr. Detail")
    doctor = _make_doctor(id=11, user_id=2, specialty="Neuro")
    db = _FakeDB(
        {
            DoctorClinicMembership: _FakeQuery([membership]),
            User: _FakeQuery([doctor_user]),
            Doctor: _FakeQuery([doctor]),
            DoctorPatient: _FakeQuery([]),
            RehabPlan: _FakeQuery([]),
        }
    )
    admin_user = _make_user(id=1, role="clinic_admin")

    result = clinic_admin.get_clinic_doctor_detail(
        doctor_user_id=2,
        db=db,
        current_user=admin_user,
        clinic_id=1,
    )

    assert result.user_id == 2
    assert result.full_name == "Dr. Detail"
    assert result.membership_status == "active"
    assert result.title == "Consultant"


def test_get_clinic_doctor_detail_rejects_non_doctor_staff_membership():
    membership = SimpleNamespace(
        id=1,
        doctor_user_id=3,
        clinic_id=1,
        status="active",
        title="Administrator",
        employment_type="employee",
    )
    staff_user = _make_user(id=3, role="clinic_admin", full_name="Clinic Admin")
    db = _FakeDB(
        {
            DoctorClinicMembership: _FakeQuery([membership]),
            User: _FakeQuery([staff_user]),
        }
    )

    with pytest.raises(HTTPException) as exc:
        clinic_admin.get_clinic_doctor_detail(
            doctor_user_id=3,
            db=db,
            current_user=_make_user(),
            clinic_id=1,
        )

    assert exc.value.status_code == 404


def test_list_join_requests_excludes_non_doctor_staff_memberships():
    created_at = datetime.now(timezone.utc)
    doctor_membership = SimpleNamespace(
        id=10,
        doctor_user_id=2,
        clinic_id=1,
        status="invited",
        initiated_by="doctor",
        title=None,
        employment_type="employee",
        created_at=created_at,
    )
    staff_membership = SimpleNamespace(
        id=11,
        doctor_user_id=3,
        clinic_id=1,
        status="invited",
        initiated_by="doctor",
        title=None,
        employment_type="employee",
        created_at=created_at,
    )
    doctor_user = _make_user(id=2, role="doctor", full_name="Real Doctor")
    staff_user = _make_user(id=3, role="nurse", full_name="Not a Doctor")
    clinic = SimpleNamespace(id=1, name="Clinic")
    db = _FakeDB(
        {
            DoctorClinicMembership: _FakeQuery([doctor_membership, staff_membership]),
            User: _FakeQuery([doctor_user, staff_user]),
            Doctor: _FakeQuery([]),
            Clinic: _FakeQuery([clinic]),
        }
    )

    result = clinic_admin.list_pending_join_requests(
        db=db,
        current_user=_make_user(),
        clinic_id=1,
        status_filter=None,
        initiated_by="doctor",
    )

    assert result.total == 1
    assert [item.doctor_user_id for item in result.requests] == [2]


def test_reject_join_request_sets_rejected_status_instead_of_delete():
    membership = SimpleNamespace(
        id=15,
        doctor_user_id=9,
        clinic_id=1,
        status="invited",
        initiated_by="doctor",  # admin only rejects doctor-initiated requests
        left_at=None,
    )
    db = _FakeDB(
        {
            DoctorClinicMembership: _FakeQuery([membership]),
            User: _FakeQuery([_make_user(id=9, role="doctor")]),
        }
    )
    admin_user = _make_user(id=1, role="clinic_admin")

    result = clinic_admin.reject_join_request(
        membership_id=15,
        db=db,
        current_user=admin_user,
        clinic_id=1,
    )

    assert result["success"] is True
    assert result["status"] == "rejected"
    assert result["action"] == "rejected"
    assert result["message"] == "Join request rejected"
    assert membership.status == "rejected"
    assert membership.left_at is not None
    assert db._committed is True
