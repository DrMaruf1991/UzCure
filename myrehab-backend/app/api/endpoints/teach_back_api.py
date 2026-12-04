"""Teach-back endpoints — v7 section 27.

The patient answers; the care team is told only when an instruction has
repeatedly failed to land. Content is returned as template KEYS so the client
renders the patient's own language — a comprehension check written for
low-literacy readers is worthless in a language they did not choose.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_current_clinic_id, get_current_user
from app.api.deps.patient_access import assert_patient_access
from app.db.database import get_db
from app.models.patient import Patient
from app.models.patient_teach_back import PatientTeachBack
from app.services import teach_back as service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/patient/teach-back", tags=["Patient App"])


class AnswerRequest(BaseModel):
    option: str


def _own_patient(db: Session, current_user, clinic_id: int) -> Patient:
    patient = (
        db.query(Patient)
        .filter(Patient.user_id == current_user.id, Patient.clinic_id == clinic_id)
        .first()
    )
    if patient is None:
        raise HTTPException(status_code=404, detail="Patient profile not found")
    return patient


@router.get("/pending")
def get_pending(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """The comprehension checks to answer now.

    Capped and safety-ordered by the service: a patient is never handed a stack
    of questions, and if they answer only one it is the one that keeps them
    safe.
    """
    if getattr(current_user, "role", None) != "patient":
        raise HTTPException(status_code=403, detail="Teach-back is answered by the patient")
    patient = _own_patient(db, current_user, clinic_id)
    checks = service.pending_for_patient(db, patient.id)
    return {"total": len(checks), "checks": [service.to_dict(c) for c in checks]}


@router.post("/{check_id}/answer")
def answer(
    check_id: int,
    body: AnswerRequest,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Record one answer.

    A wrong answer returns the explanation and, on a first miss, invites one
    more attempt. It is never reported to the patient as a failure.
    """
    if getattr(current_user, "role", None) != "patient":
        raise HTTPException(status_code=403, detail="Teach-back is answered by the patient")
    patient = _own_patient(db, current_user, clinic_id)

    check = (
        db.query(PatientTeachBack)
        .filter(PatientTeachBack.id == check_id, PatientTeachBack.patient_id == patient.id)
        .first()
    )
    if check is None:
        raise HTTPException(status_code=404, detail="Check not found")
    if check.status != "pending":
        return {"already_answered": True, **service.to_dict(check)}

    try:
        result = service.record_answer(db, check=check, option=body.option)
    except service.TeachBackError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return result


@router.get("/patient/{patient_id}")
def get_for_patient(
    patient_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Clinician view: has this patient understood their key instructions?

    Behind the canonical patient-access guard, so it follows the same
    clinic-scoped, active-assignment rule as every other patient surface.
    """
    assert_patient_access(db, current_user, patient_id, clinic_id)
    rows = (
        db.query(PatientTeachBack)
        .filter(PatientTeachBack.patient_id == patient_id)
        .order_by(PatientTeachBack.created_at.desc())
        .all()
    )
    misunderstood = [r for r in rows if r.status == "misunderstood"]
    return {
        "patient_id": patient_id,
        "total": len(rows),
        "misunderstood_count": len(misunderstood),
        "checks": [service.to_dict(r) for r in rows],
    }
