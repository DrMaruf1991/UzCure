"""
Patient Allergies API
=====================
Doctor-entered allergy intake. Feeds the plan-generation allergy cross-check
(`safety_check._scan_allergies`) so an allergen the patient reports is matched
against every exercise / supplement / food / medication the plan prescribes.

Tenancy note: `patient_allergies` carries no `clinic_id` column (v6.1 Table 24).
Rows are therefore scoped by `patient_id` after the patient is confirmed to
belong to the active clinic + assigned doctor. "add clinic_id to
patient_allergies" is a deferred migration.
"""

import logging
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps.patient_access import assert_not_system_admin
from app.api.deps import (
    get_current_clinic_id,
    require_verified_doctor,
)
from app.db.database import get_db
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.patient import Patient
from app.models.patient_allergy import PatientAllergy
from app.models.user import User

logger = logging.getLogger(__name__)
router = APIRouter()

AllergyType = Literal["DRUG", "MATERIAL", "FOOD", "ENVIRONMENTAL"]
AllergySeverity = Literal["MILD", "MODERATE", "SEVERE"]


class AllergyCreate(BaseModel):
    allergy_type: AllergyType
    allergen: str = Field(..., min_length=1, max_length=100)
    severity: AllergySeverity = "MODERATE"


class AllergyResponse(BaseModel):
    id: int
    patient_id: int
    allergy_type: str
    allergen: str
    severity: Optional[str] = None
    reported_at: Optional[str] = None
    model_config = {"from_attributes": True}


def _assert_patient_in_clinic(db: Session, patient_id: int, clinic_id: int) -> Patient:
    patient = (
        db.query(Patient).filter(Patient.id == patient_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    return patient


def _check_patient_manage_access(db: Session, patient_id: int, user: User, clinic_id: int) -> None:
    """Doctor must be actively assigned to the patient. The system admin is
    refused: allergies are clinical content, not account administration."""
    assert_not_system_admin(user)
    _assert_patient_in_clinic(db, patient_id, clinic_id)
    assignment = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(doctor_id=user.id, patient_id=patient_id, clinic_id=clinic_id),
        )
        .first()
    )
    if not assignment:
        raise HTTPException(status_code=403, detail="You are not assigned to this patient")


def _to_response(allergy: PatientAllergy) -> dict:
    return {
        "id": allergy.id,
        "patient_id": allergy.patient_id,
        "allergy_type": allergy.allergy_type,
        "allergen": allergy.allergen,
        "severity": allergy.severity,
        "reported_at": allergy.reported_at.isoformat() if allergy.reported_at else None,
    }


@router.post("/{patient_id}", response_model=AllergyResponse, status_code=201)
def create_allergy(
    patient_id: int,
    data: AllergyCreate,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Record a patient allergy (verified doctor / admin only)."""
    _check_patient_manage_access(db, patient_id, current_user, clinic_id)
    allergy = PatientAllergy(
        patient_id=patient_id,
        allergy_type=data.allergy_type,
        allergen=data.allergen.strip(),
        severity=data.severity,
        reported_by=str(current_user.id),
    )
    db.add(allergy)
    db.commit()
    db.refresh(allergy)
    # PHI: never log the allergen text — id + patient_id only.
    logger.info(
        "[Allergies] Created allergy_id=%s patient_id=%s type=%s",
        allergy.id,
        patient_id,
        allergy.allergy_type,
    )
    return _to_response(allergy)


@router.get("/{patient_id}", response_model=List[AllergyResponse])
def list_allergies(
    patient_id: int,
    allergy_type: Optional[AllergyType] = Query(None, description="Filter by allergy type"),
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """List a patient's allergies (verified doctor / admin only)."""
    _check_patient_manage_access(db, patient_id, current_user, clinic_id)
    query = db.query(PatientAllergy).filter(PatientAllergy.patient_id == patient_id)
    if allergy_type is not None:
        query = query.filter(PatientAllergy.allergy_type == allergy_type)
    rows = query.order_by(PatientAllergy.reported_at.desc()).all()
    return [_to_response(a) for a in rows]
