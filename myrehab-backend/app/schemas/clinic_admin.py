"""
Clinic Admin Schemas
====================
Request/Response schemas for clinic admin panel operations.
"""

from datetime import date, datetime, timezone
from enum import Enum
from typing import Optional, List

from pydantic import AliasChoices, BaseModel, Field, ConfigDict, model_validator


# ============================================================================
# ENUMS
# ============================================================================


class PatientGender(str, Enum):
    male = "male"
    female = "female"


class AssignmentStatus(str, Enum):
    active = "active"
    completed = "completed"
    transferred = "transferred"


# ============================================================================
# PATIENT SCHEMAS
# ============================================================================


class ClinicPatientCreate(BaseModel):
    """Create a new patient in the clinic."""

    full_name: str = Field(..., min_length=2, max_length=100)
    phone: Optional[str] = Field(None, max_length=20)
    gender: Optional[PatientGender] = None
    date_of_birth: Optional[datetime] = None
    diagnosis: Optional[str] = Field(None, max_length=500)
    notes: Optional[str] = None
    # Optional: assign to doctor immediately
    doctor_id: Optional[int] = None


class ClinicPatientUpdate(BaseModel):
    """Update patient information."""

    full_name: Optional[str] = Field(None, min_length=2, max_length=100)
    phone: Optional[str] = Field(None, max_length=20)
    gender: Optional[PatientGender] = None
    date_of_birth: Optional[datetime] = None
    diagnosis: Optional[str] = Field(None, max_length=500)
    notes: Optional[str] = None


class ClinicPatientResponse(BaseModel):
    """Patient information for clinic admin."""

    id: int
    user_id: int
    full_name: Optional[str] = None
    phone: Optional[str] = None
    gender: Optional[str] = None
    diagnosis: Optional[str] = None
    assigned_doctor_id: Optional[int] = None
    assigned_doctor_name: Optional[str] = None
    assignment_status: Optional[str] = None
    has_active_plan: bool = False
    created_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class ClinicPatientListResponse(BaseModel):
    """Paginated list of patients."""

    patients: List[ClinicPatientResponse]
    total: int
    page: int
    per_page: int
    pages: int


# ============================================================================
# DOCTOR SCHEMAS
# ============================================================================


class ClinicDoctorResponse(BaseModel):
    """Doctor information for clinic admin."""

    id: int
    user_id: int
    full_name: Optional[str] = None
    specialty: Optional[str] = None
    is_verified: bool = False
    patient_count: int = 0
    active_plans_count: int = 0
    sms_dispatched: bool = False
    action: str = "created"  # "created" | "invited" | "reopened"
    # The doctor asked for a specialty change that waits for this clinic's review.
    has_pending_specialty_change: bool = False

    model_config = ConfigDict(from_attributes=True)


class ClinicDoctorCreatedResponse(ClinicDoctorResponse):
    # Present only when this call created the account, or it had no password
    # yet and the doctor has no tie to another clinic.
    login: Optional[str] = None
    temporary_password: Optional[str] = None
    password_expires_at: Optional[datetime] = None
    must_change_password: bool = False


class ClinicDoctorCreate(BaseModel):
    """Create or invite a doctor for the clinic (phone-based find-or-create).

    Replaces the old separate create+invite flow.
    - If the phone is new → new doctor account is created (active membership, setup SMS sent).
    - If the phone belongs to an existing doctor → invitation is created (invited membership).
    """

    full_name: str = Field(..., min_length=2, max_length=100)
    phone: str = Field(..., max_length=20)
    specialty: Optional[str] = Field(default=None, max_length=100)
    title: Optional[str] = Field(default=None, max_length=100)
    employment_type: Optional[str] = Field(default="employee", max_length=30)


class ClinicDoctorListResponse(BaseModel):
    """List of doctors in clinic."""

    doctors: List[ClinicDoctorResponse]
    total: int


class PendingSpecialtyChange(BaseModel):
    """A verified doctor's requested re-classification (GET /eb-feed/profession `pending_change`)."""

    specialty: str
    subspecialties: List[str] = []
    requested_at: Optional[datetime] = None


class ClinicDoctorDetailResponse(BaseModel):
    """Detailed doctor information in clinic scope."""

    id: int
    user_id: int
    full_name: Optional[str] = None
    phone: Optional[str] = None
    specialty: Optional[str] = None
    is_verified: bool = False
    is_active: bool = True
    membership_status: str
    title: Optional[str] = None
    employment_type: Optional[str] = None
    patient_count: int = 0
    active_plans_count: int = 0
    license_number: Optional[str] = None
    license_expires_at: Optional[date] = None
    specialty_status: Optional[str] = None
    # Approve or reject it with POST /doctors/{id}/specialty/review.
    pending_specialty_change: Optional[PendingSpecialtyChange] = None


class ClinicDoctorUpdate(BaseModel):
    """Update doctor membership/profile from clinic admin panel."""

    full_name: Optional[str] = Field(None, min_length=2, max_length=100)
    phone: Optional[str] = Field(None, max_length=20)
    title: Optional[str] = Field(None, max_length=100)
    employment_type: Optional[str] = Field(None, max_length=30)
    is_active: Optional[bool] = None
    # Specialty is set only via PUT /doctors/{id}/specialty, which enforces the
    # canonical vocabulary and writes the audit. Forbidding unknown fields makes
    # a client still sending `specialty` here get a 422, not a silent no-op.
    model_config = ConfigDict(extra="forbid")


class DoctorSpecialtyAssignRequest(BaseModel):
    """Clinic admin assigns a doctor's specialty from the canonical vocabulary."""

    specialty: str = Field(..., max_length=100)
    subspecialties: Optional[List[str]] = None


class DoctorSpecialtyReviewRequest(BaseModel):
    """Clinic admin approves or rejects a doctor's pending specialty change."""

    approve: bool
    reason: Optional[str] = Field(None, max_length=200)

    @model_validator(mode="after")
    def _reason_on_rejection(self):
        if not self.approve and not (self.reason or "").strip():
            raise ValueError("reason is required when rejecting")
        return self


class DoctorSpecialtyResponse(BaseModel):
    doctor_user_id: int
    # null while the stored value is the "unspecified" placeholder (public_specialty()).
    specialty: Optional[str] = None
    subspecialties: List[str] = []
    specialty_status: str
    specialty_version: int
    specialty_confirmed_at: Optional[datetime] = None


# ============================================================================
# ASSIGNMENT SCHEMAS
# ============================================================================


class PatientAssignRequest(BaseModel):
    """Assign patient to a doctor."""

    doctor_id: int
    notes: Optional[str] = None


class PatientAssignResponse(BaseModel):
    """Assignment result."""

    success: bool
    patient_id: int
    doctor_id: int
    message: str


class PatientUnassignRequest(BaseModel):
    """Unassign patient from doctor."""

    reason: Optional[str] = None


class SoftDeleteResponse(BaseModel):
    """Generic soft-delete response."""

    success: bool
    message: str


# ============================================================================
# JOIN REQUEST SCHEMAS
# ============================================================================


class ClinicListItem(BaseModel):
    """Clinic information for listing."""

    id: int
    name: str
    city: Optional[str] = None
    country: str = "UZ"
    is_active: bool = True

    model_config = ConfigDict(from_attributes=True)


class ClinicListForDoctorsResponse(BaseModel):
    """List of clinics available for doctors to join."""

    clinics: List[ClinicListItem]
    total: int


class DoctorVerificationRequest(BaseModel):
    """Verify or reject a doctor, recording what the decision rested on."""

    approve: bool
    license_number: Optional[str] = Field(None, max_length=64)
    license_expires_at: Optional[date] = None
    note: Optional[str] = Field(
        None, max_length=1000, validation_alias=AliasChoices("note", "notes")
    )

    @model_validator(mode="after")
    def _evidence(self):
        if not self.approve and not (self.note or "").strip():
            raise ValueError("note is required when rejecting")
        if self.approve and not (self.license_number or "").strip():
            raise ValueError("license_number is required when approving")
        # A rejection may well rest on an expired license, so only approval
        # needs a license still valid today (UTC, not the server's local date).
        today = datetime.now(timezone.utc).date()
        if self.approve and self.license_expires_at and self.license_expires_at <= today:
            raise ValueError("license_expires_at must be in the future")
        return self


class DoctorVerificationResponse(BaseModel):
    """Doctor verification result."""

    status: str
    doctor_user_id: int
    is_verified: bool
    verified_at: Optional[datetime]
    verified_by: Optional[int]
    license_number: Optional[str] = None
    license_expires_at: Optional[date] = None


class DoctorJoinRequestCreate(BaseModel):
    """Doctor sends join request to a clinic."""

    clinic_id: int
    message: Optional[str] = Field(None, max_length=500)


class DoctorInviteCreate(BaseModel):
    """Clinic admin invites doctor by user ID."""

    doctor_user_id: int
    title: Optional[str] = Field(None, max_length=100)
    employment_type: Optional[str] = Field(default="employee", max_length=30)


class JoinRequestResponse(BaseModel):
    """Join request/invitation information."""

    id: int
    doctor_user_id: int
    doctor_name: Optional[str] = None
    doctor_specialty: Optional[str] = None
    clinic_id: int
    clinic_name: Optional[str] = None
    status: str  # invited, active, suspended, left
    initiated_by: str  # admin, doctor
    direction: Optional[str] = None  # incoming | outgoing (doctor-facing convenience)
    title: Optional[str] = None
    employment_type: str
    created_at: datetime
    action: Optional[str] = None  # created | reopened | approved | accepted | rejected
    message: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class JoinRequestListResponse(BaseModel):
    """List of join requests."""

    requests: List[JoinRequestResponse]
    total: int


class JoinRequestApprovalRequest(BaseModel):
    """Approve or reject join request."""

    title: Optional[str] = Field(None, max_length=100)
    employment_type: Optional[str] = Field(default="employee", max_length=30)


# ============================================================================
# STATISTICS SCHEMAS
# ============================================================================


class ClinicStatsResponse(BaseModel):
    """Clinic statistics for admin dashboard."""

    total_patients: int = 0
    total_doctors: int = 0
    active_plans: int = 0
    unassigned_patients: int = 0
    patients_this_month: int = 0
    plans_this_month: int = 0
    pending_join_requests: int = 0
    unverified_doctors: int = 0
    total_active_assignments: int = 0
    doctors_with_patients: int = 0
    plans_draft: int = 0


# ============================================================================
# CLINIC INFO (self-clinic profile for clinic admin)
# ============================================================================


class ClinicInfoResponse(BaseModel):
    """Self-clinic profile returned to the clinic admin for the Settings page."""

    id: int
    name: str
    slug: str
    address: Optional[str] = None
    city: Optional[str] = None
    country: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    license_number: Optional[str] = None
    plan_tier: Optional[str] = None
    website: Optional[str] = None
    founded_year: Optional[int] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ClinicInfoUpdateRequest(BaseModel):
    """Updatable fields on the clinic admin's own clinic profile."""

    name: Optional[str] = Field(None, min_length=2, max_length=200)
    address: Optional[str] = Field(None, max_length=500)
    city: Optional[str] = Field(None, max_length=100)
    country: Optional[str] = Field(None, max_length=100)
    phone: Optional[str] = Field(None, max_length=50)
    email: Optional[str] = Field(None, max_length=200)
    website: Optional[str] = Field(None, max_length=200)
    founded_year: Optional[int] = Field(None, ge=1800, le=2100)


# ============================================================================
# Password change + session revoke
# ============================================================================


class PasswordChangeRequest(BaseModel):
    """Change the current user's password."""

    old_password: str = Field(..., min_length=1, max_length=200)
    new_password: str = Field(..., min_length=8, max_length=200)


class PasswordChangeResponse(BaseModel):
    status: str = "ok"
    message: str = "Password updated"


class SessionRevokeResponse(BaseModel):
    status: str = "revoked"
    session_id: int
