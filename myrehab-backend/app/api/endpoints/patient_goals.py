"""
Patient Goals Endpoints
========================
CRUD for patient rehabilitation goals.
"""

import logging
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import Optional
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.api.deps import get_current_user, get_current_clinic_id
from app.models.patient_goal import PatientGoal
from app.models.doctor_patient import DoctorPatient, active_assignment_filter

logger = logging.getLogger(__name__)
from app.schemas.responses import PatientGoalListResponse, PatientGoalActionResponse

router = APIRouter()


class GoalCreate(BaseModel):
    goal_text: str
    category: Optional[str] = "mobility"
    priority: Optional[int] = 1


def _verify_doctor_patient_access(db: Session, doctor_id: int, patient_id: int, clinic_id: int):
    """Verify the doctor has an ACTIVE assignment to this patient IN this clinic.

    Mirrors the canonical guard (app/api/deps/patient_access.py): the ownership
    predicate is an *active* DoctorPatient row scoped to the resolved clinic.
    Without the clinic + status filters (the prior bug), a revoked/discharged or
    cross-clinic assignment still conferred read/write access to the patient's
    goals.
    """
    rel = (
        db.query(DoctorPatient.id)
        .filter(
            active_assignment_filter(
                doctor_id=doctor_id, patient_id=patient_id, clinic_id=clinic_id
            ),
        )
        .first()
    )
    if not rel:
        raise HTTPException(403, "No relationship with this patient")


@router.get("/{patient_id}/goals", response_model=PatientGoalListResponse)
def get_patient_goals(
    patient_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get goals for a patient. Accessible by assigned doctor or the patient."""
    if current_user.role == "doctor":
        _verify_doctor_patient_access(db, current_user.id, patient_id, clinic_id)
    elif current_user.role == "patient":
        from app.models.patient import Patient

        patient = (
            db.query(Patient)
            .filter(
                Patient.user_id == current_user.id,
                Patient.clinic_id == clinic_id,
            )
            .first()
        )
        if not patient or patient.id != patient_id:
            raise HTTPException(403, "Access denied")
    else:
        # nurse, caregiver, clinic_admin and the system admin alike: goals are
        # clinical content reached only through the treating relationship.
        raise HTTPException(403, "Access denied")

    goals = (
        db.query(PatientGoal)
        .filter(
            PatientGoal.patient_id == patient_id,
            PatientGoal.is_active == True,
        )
        .order_by(PatientGoal.created_at.desc())
        .all()
    )

    return {
        "patient_id": patient_id,
        "goals": [
            {
                "id": g.id,
                "goal_text": g.goal_text_en,
                "category": g.goal_type,
                "is_active": g.is_active,
                "target_date": g.target_date.isoformat() if g.target_date else None,
                "created_at": g.created_at.isoformat() if g.created_at else None,
            }
            for g in goals
        ],
    }


@router.post("/{patient_id}/goals", response_model=PatientGoalActionResponse)
def create_patient_goal(
    patient_id: int,
    body: GoalCreate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Create a goal for a patient. Doctor only."""
    if current_user.role != "doctor":
        raise HTTPException(403, "Only doctors can create goals")
    _verify_doctor_patient_access(db, current_user.id, patient_id, clinic_id)

    goal = PatientGoal(
        patient_id=patient_id,
        goal_text_en=body.goal_text,
        goal_type=body.category,
        is_active=True,
    )
    db.add(goal)
    db.commit()
    db.refresh(goal)

    logger.info(f"[GOALS] Created goal {goal.id} for patient {patient_id}")
    return {
        "status": "created",
        "goal_id": goal.id,
    }
