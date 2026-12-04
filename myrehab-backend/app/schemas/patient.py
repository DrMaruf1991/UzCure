from pydantic import BaseModel, Field, ConfigDict
from typing import Optional, List
from datetime import datetime, timezone

from app.core.language_utils import STORABLE_LANGUAGE_PATTERN


class PatientResponse(BaseModel):
    id: int
    user_id: int = 0
    doctor_name: Optional[str] = None
    diagnosis: Optional[str] = None
    name: Optional[str] = None
    phone: Optional[str] = None
    primary_language: Optional[str] = Field(default=None, pattern=STORABLE_LANGUAGE_PATTERN)

    model_config = ConfigDict(from_attributes=True)


class PatientProfileUpdate(BaseModel):
    name: str
    phone: str


class PatientPutRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    phone: str = Field(..., min_length=9, max_length=20)
    diagnosis: Optional[str] = Field(default=None, max_length=500)
    primary_language: Optional[str] = Field(default=None, pattern=STORABLE_LANGUAGE_PATTERN)


class PatientPatchRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=100)
    phone: Optional[str] = Field(default=None, min_length=9, max_length=20)
    diagnosis: Optional[str] = Field(default=None, max_length=500)
    primary_language: Optional[str] = Field(default=None, pattern=STORABLE_LANGUAGE_PATTERN)


class PatientDeleteResponse(BaseModel):
    status: str
    patient_id: int
    soft_deleted: bool = True


class CreatePatientRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=100)
    phone: Optional[str] = Field(default=None, min_length=9, max_length=20)
    diagnosis: Optional[str] = Field(default=None, max_length=500)


class CreatePatientResponse(BaseModel):
    status: str = "created"
    patient_id: int
    user_id: int
    assigned_doctor_id: Optional[int] = None
    created_new_user: bool
    created_new_enrollment: bool
    sms_dispatched: bool = False


class PatientAssignedDoctorItem(BaseModel):
    doctor_user_id: int
    full_name: Optional[str] = None
    specialty: Optional[str] = None
    assignment_role: Optional[str] = None
    assigned_at: Optional[datetime] = None
    is_verified: bool = False


class PatientAssignedDoctorsResponse(BaseModel):
    patient_id: int
    doctors: List[PatientAssignedDoctorItem]


class PatientDashboardResponse(BaseModel):
    patient: PatientResponse
    active_plan_id: Optional[int] = None
    today_tasks_count: int = 0
    today_completed: int = 0
    compliance_rate: float = 0.0
    current_pain_score: Optional[int] = None
    streak_days: int = 0


class PatientExportResponse(BaseModel):
    patient: PatientResponse
    plans: List[dict] = []
    progress_records: List[dict] = []
    consent_history: List[dict] = []
    generated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )  # P2-4 FIX: was naive
