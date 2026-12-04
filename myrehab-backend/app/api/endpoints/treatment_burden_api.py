"""Treatment burden for a patient — v7 section 27.

Surfaces the total daily load a patient carries so it is in front of the
clinician who approves or reviews their plan. See services/treatment_burden.py
for what is counted and, importantly, for what this deliberately does NOT do:
it applies no threshold and removes no prescribed care.

Access uses the canonical guard (api/deps/patient_access.assert_patient_access)
rather than a local re-implementation, so this endpoint cannot drift from the
clinic-scoped, active-assignment rule the rest of the patient surfaces enforce.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_clinic_id, get_current_user
from app.api.deps.patient_access import assert_patient_access
from app.db.database import get_db
from app.services.treatment_burden import compute_patient_burden

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/{patient_id}/treatment-burden")
def get_treatment_burden(
    patient_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """What this patient is actually asked to do in a day, and what it is made of.

    Returns composition and a total. It returns no verdict: whether a load is
    excessive depends on the patient, and v7 forbids inventing a clinically
    meaningful threshold.
    """
    assert_patient_access(db, current_user, patient_id, clinic_id)
    return compute_patient_burden(db, patient_id).to_dict()
