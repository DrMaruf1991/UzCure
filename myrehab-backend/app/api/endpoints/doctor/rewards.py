"""Doctor reward audit endpoint.

Wires the existing ``aggregate_doctor_audit()`` service to a route. The service
was written for ``GET /api/doctor/rewards/audit`` (see its docstring) but no
router exposed it, so the frontend call 404'd and the doctor's rewards-audit
panel showed empty forever (production audit finding C-4).
"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_user_id_as_int, require_verified_doctor
from app.api.deps.tenant import get_current_clinic_id
from app.db.database import get_db
from app.services.doctor_rewards_service import aggregate_doctor_audit

router = APIRouter()


@router.get("/rewards/audit", response_model=dict)
def get_doctor_rewards_audit(
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Return the reward-audit aggregate for the calling doctor in their clinic.

    Scoped to the authenticated verified doctor and their current clinic; the
    underlying service filters the ledger on both ``doctor_id`` and
    ``clinic_id``, so cross-doctor / cross-clinic data is never exposed.
    """
    doctor_user_id = get_user_id_as_int(current_user)
    return aggregate_doctor_audit(db, doctor_user_id=doctor_user_id, clinic_id=clinic_id)
