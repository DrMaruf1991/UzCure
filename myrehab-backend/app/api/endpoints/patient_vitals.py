"""
Patient Vital Signs CRUD API
==============================
FEATURE-01: Direct vitals management for doctors and nurses.
No fixed vital-sign cut-off is applied in this module.
"""

import logging
from app.core.clinic_time import clinic_today
from typing import Optional, List

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.schemas.responses import GenericEndpointResponse
from app.api.deps import get_current_user, require_role, get_current_clinic_id
from app.api.deps.patient_access import assert_not_system_admin
from app.models.patient_vital_sign import PatientVitalSign
from app.models.patient import Patient
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.user import User
from app.services import vital_alerts

logger = logging.getLogger(__name__)
router = APIRouter()


class VitalSignCreate(BaseModel):
    blood_pressure: Optional[str] = Field(None, description="BP in SYS/DIA format, e.g. 120/80")
    systolic_bp: Optional[int] = Field(None, ge=50, le=300, description="Systolic BP mmHg")
    diastolic_bp: Optional[int] = Field(None, ge=20, le=200, description="Diastolic BP mmHg")
    heart_rate: Optional[int] = Field(None, ge=20, le=250, description="Heart rate bpm")
    respiratory_rate: Optional[int] = Field(None, ge=4, le=60, description="Breaths/min")
    temperature: Optional[float] = Field(None, ge=34.0, le=43.0, description="Celsius")
    oxygen_saturation: Optional[int] = Field(None, ge=50, le=100, description="SpO2 %")
    spo2: Optional[int] = Field(None, ge=50, le=100, description="SpO2 %")
    blood_glucose: Optional[float] = Field(
        None, ge=10.0, le=1000.0, description="Blood glucose mg/dL"
    )
    pain_level: Optional[int] = Field(None, ge=0, le=10, description="Pain level 0-10")
    weight_kg: Optional[float] = Field(None, ge=1.0, le=500.0)
    height_cm: Optional[float] = Field(None, ge=30.0, le=280.0)
    position: Optional[str] = Field(None, description="supine, sitting, standing")
    is_resting: bool = Field(True)
    notes: Optional[str] = Field(None, max_length=500)

    @model_validator(mode="before")
    @classmethod
    def normalize_legacy_payload(cls, value):
        if not isinstance(value, dict):
            return value

        aliases = {
            "systolic": "systolic_bp",
            "sbp": "systolic_bp",
            "diastolic": "diastolic_bp",
            "dbp": "diastolic_bp",
            "heartRate": "heart_rate",
            "pulse": "heart_rate",
            "respRate": "respiratory_rate",
            "respiratoryRate": "respiratory_rate",
            "temp": "temperature",
            "temperature_c": "temperature",
            "temperatureC": "temperature",
            "oxygen_saturation": "spo2",
            "o2_saturation": "spo2",
            "spo2_percent": "spo2",
            "glucose": "blood_glucose",
            "blood_sugar": "blood_glucose",
            "bloodGlucose": "blood_glucose",
            "weight": "weight_kg",
            "height": "height_cm",
            "resting": "is_resting",
        }
        normalized = dict(value)
        for old_key, new_key in aliases.items():
            if old_key in normalized and new_key not in normalized:
                normalized[new_key] = normalized[old_key]

        raw_bp = normalized.get("blood_pressure")
        if raw_bp and (
            normalized.get("systolic_bp") is None or normalized.get("diastolic_bp") is None
        ):
            parts = str(raw_bp).split("/")
            if len(parts) == 2:
                try:
                    normalized.setdefault("systolic_bp", int(parts[0].strip()))
                    normalized.setdefault("diastolic_bp", int(parts[1].strip()))
                except ValueError:
                    pass

        for key, raw_value in list(normalized.items()):
            if raw_value == "":
                normalized[key] = None

        return normalized

    @field_validator("position")
    @classmethod
    def validate_position(cls, v):
        if v and v.lower() not in ("supine", "sitting", "standing"):
            raise ValueError("Position must be: supine, sitting, or standing")
        return v.lower() if v else v

    @model_validator(mode="after")
    def diastolic_below_systolic(self):
        if (
            self.systolic_bp is not None
            and self.diastolic_bp is not None
            and self.diastolic_bp >= self.systolic_bp
        ):
            raise ValueError("diastolic_bp must be lower than systolic_bp")
        return self


class VitalSignResponse(BaseModel):
    id: int
    patient_id: int
    recorded_by: Optional[int] = None
    systolic_bp: Optional[int] = None
    diastolic_bp: Optional[int] = None
    heart_rate: Optional[int] = None
    respiratory_rate: Optional[int] = None
    temperature: Optional[float] = None
    spo2: Optional[int] = None
    blood_glucose: Optional[float] = None
    weight_kg: Optional[float] = None
    height_cm: Optional[float] = None
    bmi: Optional[float] = None
    map_mmhg: Optional[int] = None
    position: Optional[str] = None
    is_resting: bool = True
    notes: Optional[str] = None
    recorded_at: Optional[str] = None
    model_config = {"from_attributes": True}


class VitalSignListResponse(BaseModel):
    patient_id: int
    total: int
    vitals: List[VitalSignResponse]


_ACTIVE_ENROLLMENT_STATES = ("active", "enrolled", "in_treatment", "intake_complete")


def _get_self_patient(db: Session, user: User, clinic_id: int) -> Optional[Patient]:
    enrollment = getattr(user, "current_patient_enrollment", None)
    if isinstance(enrollment, Patient) and enrollment.clinic_id == clinic_id:
        return enrollment
    return (
        db.query(Patient)
        .filter(
            Patient.user_id == user.id,
            Patient.clinic_id == clinic_id,
            Patient.enrollment_status.in_(_ACTIVE_ENROLLMENT_STATES),
        )
        .first()
    )


def _check_patient_access(db: Session, patient_id: int, user: User, clinic_id: int) -> None:
    # Vitals are clinical content. The system admin is refused before any
    # lookup, so a 404-vs-403 difference cannot confirm which patients exist.
    assert_not_system_admin(user)
    if user.role == "patient":
        patient = _get_self_patient(db, user, clinic_id)
        if patient and patient.id == patient_id:
            return
        raise HTTPException(status_code=403, detail="You are not assigned to this patient")
    assignment = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(doctor_id=user.id, patient_id=patient_id, clinic_id=clinic_id),
        )
        .first()
    )
    if not assignment:
        raise HTTPException(status_code=403, detail="You are not assigned to this patient")


def _compute_derived(vital: PatientVitalSign) -> None:
    if vital.weight_kg and vital.height_cm and vital.height_cm > 0:
        height_m = float(vital.height_cm) / 100.0
        vital.bmi = round(float(vital.weight_kg) / (height_m**2), 1)
    if vital.systolic_bp and vital.diastolic_bp:
        vital.map_mmhg = round(vital.diastolic_bp + (vital.systolic_bp - vital.diastolic_bp) / 3)


def _to_response(vital: PatientVitalSign) -> dict:
    return {
        "id": vital.id,
        "patient_id": vital.patient_id,
        "recorded_by": vital.recorded_by,
        "systolic_bp": vital.systolic_bp,
        "diastolic_bp": vital.diastolic_bp,
        "heart_rate": vital.heart_rate,
        "respiratory_rate": vital.respiratory_rate,
        "temperature": float(vital.temperature) if vital.temperature else None,
        "spo2": vital.spo2,
        "blood_glucose": float(vital.blood_glucose) if vital.blood_glucose else None,
        "weight_kg": float(vital.weight_kg) if vital.weight_kg else None,
        "height_cm": float(vital.height_cm) if vital.height_cm else None,
        "bmi": float(vital.bmi) if vital.bmi else None,
        "map_mmhg": vital.map_mmhg,
        "position": vital.position,
        "is_resting": vital.is_resting,
        "notes": vital.notes,
        "recorded_at": str(vital.recorded_at) if vital.recorded_at else None,
    }


def _sync_pain_level_to_daily_log(
    db: Session, patient_id: int, pain_level: Optional[int], notes: Optional[str]
) -> None:
    if pain_level is None:
        return
    today = clinic_today()
    from app.services.daily_log_repo import get_or_create_daily_log

    log = get_or_create_daily_log(db, patient_id, today)
    log.pain_score = pain_level
    if notes:
        log.pain_notes = notes


# ═══════════════════════════════════════════════════════════════════════
# PATIENT ENDPOINTS
# ═══════════════════════════════════════════════════════════════════════


@router.get("/my", response_model=VitalSignListResponse)
def get_my_vitals(
    limit: int = Query(20, ge=1, le=100),
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Patient views their own vital sign history."""
    patient = _get_self_patient(db, current_user, clinic_id)
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")

    vitals = (
        db.query(PatientVitalSign)
        .join(Patient, Patient.id == PatientVitalSign.patient_id)
        .filter(
            PatientVitalSign.patient_id == patient.id,
            Patient.clinic_id == clinic_id,
        )
        .order_by(PatientVitalSign.recorded_at.desc())
        .limit(limit)
        .all()
    )

    return {
        "patient_id": patient.id,
        "total": len(vitals),
        "vitals": [_to_response(v) for v in vitals],
    }


@router.post("/my", response_model=VitalSignResponse, status_code=201)
def create_my_vital_sign(
    data: VitalSignCreate,
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Patient records their own vital signs without passing a patient_id in the URL."""
    patient = _get_self_patient(db, current_user, clinic_id)
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    return create_vital_sign(
        patient_id=patient.id,
        data=data,
        current_user=current_user,
        db=db,
        clinic_id=clinic_id,
    )


# ═══════════════════════════════════════════════════════════════════════
# DOCTOR/NURSE ENDPOINTS
# ═══════════════════════════════════════════════════════════════════════


@router.post("/{patient_id}", response_model=VitalSignResponse, status_code=201)
def create_vital_sign(
    patient_id: int,
    data: VitalSignCreate,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Record new vital signs. Feeds into safety gate (Fix #4).

    THE READING IS STORED, then judged only against the ranges the doctor set
    for this patient (owner decision D6, 2026-10-24); there are no built-in
    cut-offs. A reading outside a range sends one warning notice per assigned
    doctor (at most one per vital per patient per clinic day, no escalation).
    A failure while evaluating never fails the save. The patient gets no alert
    and the response carries none; the doctor reads the history
    (`GET /patient-vitals/{patient_id}`).
    """
    _check_patient_access(db, patient_id, current_user, clinic_id)
    vital_fields = [
        data.systolic_bp,
        data.diastolic_bp,
        data.heart_rate,
        data.respiratory_rate,
        data.temperature,
        data.spo2,
        data.blood_glucose,
        data.weight_kg,
        data.height_cm,
        data.pain_level,
    ]
    if not any(v is not None for v in vital_fields):
        raise HTTPException(status_code=400, detail="At least one vital sign is required")

    vital = PatientVitalSign(
        patient_id=patient_id,
        recorded_by=current_user.id,
        systolic_bp=data.systolic_bp,
        diastolic_bp=data.diastolic_bp,
        heart_rate=data.heart_rate,
        respiratory_rate=data.respiratory_rate,
        temperature=data.temperature,
        spo2=data.spo2,
        blood_glucose=data.blood_glucose,
        weight_kg=data.weight_kg,
        height_cm=data.height_cm,
        position=data.position,
        is_resting=data.is_resting,
        notes=data.notes,
    )
    _compute_derived(vital)
    db.add(vital)
    _sync_pain_level_to_daily_log(db, patient_id, data.pain_level, data.notes)
    db.commit()
    db.refresh(vital)
    logger.info(f"[Vitals] Created #{vital.id} for patient {patient_id} by user {current_user.id}")
    vital_alerts.evaluate_reading(db, vital, clinic_id)

    return _to_response(vital)


def recent_vitals(db: Session, patient_id: int, limit: int) -> List[dict]:
    """A patient's vitals, newest first. Access is the caller's job."""
    vitals = (
        db.query(PatientVitalSign)
        .filter(PatientVitalSign.patient_id == patient_id)
        .order_by(PatientVitalSign.recorded_at.desc())
        .limit(limit)
        .all()
    )
    return [_to_response(v) for v in vitals]


@router.get("/{patient_id}", response_model=VitalSignListResponse)
def get_patient_vitals(
    patient_id: int,
    limit: int = Query(20, ge=1, le=100),
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get vital sign history (newest first)."""
    _check_patient_access(db, patient_id, current_user, clinic_id)
    vitals = recent_vitals(db, patient_id, limit)
    return {"patient_id": patient_id, "total": len(vitals), "vitals": vitals}


@router.get("/{patient_id}/latest", response_model=VitalSignResponse)
def get_latest_vitals(
    patient_id: int,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get most recent vitals (same query as generation pipeline Fix #4)."""
    _check_patient_access(db, patient_id, current_user, clinic_id)
    vital = (
        db.query(PatientVitalSign)
        .filter(
            PatientVitalSign.patient_id == patient_id,
        )
        .order_by(PatientVitalSign.recorded_at.desc())
        .first()
    )
    if not vital:
        raise HTTPException(status_code=404, detail="No vital signs recorded for this patient")
    return _to_response(vital)


@router.delete("/{patient_id}/{vital_id}", status_code=200, response_model=GenericEndpointResponse)
def delete_vital_sign(
    patient_id: int,
    vital_id: int,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Delete erroneous record (recorder or admin only)."""
    _check_patient_access(db, patient_id, current_user, clinic_id)
    vital = (
        db.query(PatientVitalSign)
        .filter(
            PatientVitalSign.id == vital_id,
            PatientVitalSign.patient_id == patient_id,
        )
        .first()
    )
    if not vital:
        raise HTTPException(status_code=404, detail="Vital sign record not found")
    if vital.recorded_by != current_user.id:
        raise HTTPException(status_code=403, detail="Only the recorder can delete")
    db.delete(vital)
    db.commit()
    logger.info(f"[Vitals] Deleted #{vital_id} for patient {patient_id} by user {current_user.id}")
    return {"message": "Vital sign record deleted", "id": vital_id}
