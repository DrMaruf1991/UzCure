"""
Nurse API — nurse-specific aggregate endpoints.
Serves /api/nurse/* routes that the Flutter nurse home screen calls.
"""

from typing import Any, Dict, List

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from sqlalchemy import distinct, or_, and_

from app.db.database import get_db
from app.api.deps import require_roles
from app.models.nurse_visit import NurseVisit
from app.models.patient import Patient
from app.models.user import User

router = APIRouter()


# The nurse home screen (web + Flutter) consumes a bare array of patient rows,
# so the response is a list — not an object wrapper.
@router.get("/patients", response_model=List[Dict[str, Any]])
def get_nurse_patients(
    current_user=Depends(require_roles(["nurse"])),
    db: Session = Depends(get_db),
):
    """
    Returns unique patients assigned to this nurse (via nurse_visits).
    Flutter nurse_home_screen.dart expects: List[{patient_id, patient_name, full_name}]
    """
    nurse_name = current_user.full_name or str(current_user.id)

    # D-04: prefer the reliable FK link; fall back to legacy name match only
    # after the dependency has proved the caller is actually a nurse. Without
    # the role gate, a non-nurse sharing that historical display name could
    # retrieve another clinician's patient identities.
    patient_ids = [
        r[0]
        for r in db.query(distinct(NurseVisit.patient_id))
        .filter(
            or_(
                NurseVisit.assigned_nurse_user_id == current_user.id,
                and_(
                    NurseVisit.assigned_nurse_user_id.is_(None),
                    NurseVisit.assigned_nurse == nurse_name,
                ),
            )
        )
        .all()
    ]

    patients = db.query(Patient).filter(Patient.id.in_(patient_ids)).all()
    user_ids = [p.user_id for p in patients if p.user_id]
    users = (
        {u.id: u for u in db.query(User).filter(User.id.in_(user_ids)).all()} if user_ids else {}
    )
    results = []
    for patient in patients:
        user = users.get(patient.user_id)
        results.append(
            {
                "patient_id": patient.id,
                "patient_name": user.full_name if user else "Unknown",
                "full_name": user.full_name if user else "Unknown",
            }
        )
    return results
