from app.models.patient import Patient, PatientEnrollment
from app.models.doctor_patient import DoctorPatient
from app.models.doctor import Doctor
from app.models.user import User


def test_user_model_is_not_clinic_bound():
    user = User()
    assert not hasattr(user, "clinic_id")
    assert not hasattr(user, "active_clinic_id")


def test_user_role_helpers_still_work():
    user = User(role="doctor")
    assert user.is_doctor is True
    assert user.is_admin is False
    assert user.is_patient is False


def test_doctor_patient_is_active_assignment_reflects_status_and_end_date():
    link = DoctorPatient(status="active", episode_ended_at=None)
    assert link.is_active_assignment is True

    link.status = "completed"
    assert link.is_active_assignment is False


def test_patient_enrollment_alias_points_to_patient_model():
    assert PatientEnrollment is Patient


def test_doctor_patient_semantic_alias_fields_map_to_legacy_columns():
    link = DoctorPatient(doctor_id=7, patient_id=11, clinic_id=3)
    assert link.doctor_user_id == 7
    assert link.patient_enrollment_id == 11

def test_user_verified_doctor_property_uses_doctor_profile():
    user = User(role="doctor")
    assert user.is_verified_doctor is False

    user.doctor_profile = Doctor(is_verified=True)
    assert user.is_verified_doctor is True
