"""
Plan Delivery Confirmation Endpoints
=====================================
Tracks patient plan delivery lifecycle: delivered -> opened -> acknowledged.
"""

import logging
from datetime import datetime, timezone
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from typing import Optional
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.api.deps import get_current_clinic_id, require_patient
from app.core.exception_handler import AppException
from app.core.messages import MessageKey
from app.models.plan_delivery_confirmation import PlanDeliveryConfirmation
from app.models.patient import Patient
from app.domain.plan.lifecycle import PlanStatus
from app.services.patient_plan_access import require_readable_plan

logger = logging.getLogger(__name__)
from app.schemas.responses import PlanDeliveryResponse, PlanDeliveryActionResponse

# Every route here is patient-only (require_patient). A doctor was told
# "Patient not found" (36 times for one plan, spec §2.2) and now gets 403.
# Doctors read delivery from GET /api/plans/jobs/{id}/activation.
router = APIRouter()


class AcknowledgeRequest(BaseModel):
    read_duration_seconds: Optional[int] = None


def _get_patient_plan(db: Session, plan_id: int, user, clinic_id: int) -> tuple:
    """Verify user is the patient for this plan (scoped to the active clinic)."""
    patient = (
        db.query(Patient)
        .filter(
            Patient.user_id == user.id,
            Patient.clinic_id == clinic_id,
        )
        .first()
    )
    if not patient:
        raise AppException.not_found(MessageKey.PATIENT_NOT_FOUND)
    # The shared patient projection, so this route cannot serve a plan the
    # reads refuse: ownership plus `status IN (delivered, active)` let an
    # UNAPPROVED row whose status merely said "delivered" be opened and
    # acknowledged, although no read would show it.
    #
    # Deliberately `require_readable_plan`, NOT `require_actionable_plan`: a
    # superseded version stays acknowledgeable. Acknowledging a document you
    # really received is a historical fact about a delivery that really
    # happened, refusing it would leave the record permanently saying "never
    # acknowledged" for a plan the patient actually read, and these writes
    # touch PlanDeliveryConfirmation only — no plan state, no schedule.
    plan = require_readable_plan(db, patient_id=patient.id, clinic_id=clinic_id, plan_id=plan_id)
    # Kept as a second boundary for callers and test doubles that do not
    # evaluate SQLAlchemy predicates.
    if plan.status not in {PlanStatus.DELIVERED.value, PlanStatus.ACTIVE.value}:
        raise AppException.not_found(MessageKey.PLAN_NOT_FOUND)
    return patient, plan


def _find_confirmation(db: Session, plan_id: int, patient_id: int):
    return (
        db.query(PlanDeliveryConfirmation)
        .filter(
            PlanDeliveryConfirmation.plan_id == plan_id,
            PlanDeliveryConfirmation.patient_id == patient_id,
        )
        .first()
    )


def _get_or_create_confirmation(
    db: Session, plan_id: int, patient_id: int, clinic_id: int | None = None
) -> PlanDeliveryConfirmation:
    """The one delivery record of (plan, patient), created when absent.

    The identity is the database's (uq_plan_delivery_confirmation_plan_patient,
    v1209). A plain look-then-insert let two concurrent requests (the screen's
    "opened" and the patient's "acknowledge") each insert a row; the readers
    then took whichever `.first()` returned, and an acknowledged plan could read
    as unacknowledged. The insert runs in a savepoint: a concurrent creator's
    committed row makes it fail on the unique key, and that row is the answer.
    """
    conf = _find_confirmation(db, plan_id, patient_id)
    if conf is not None:
        return conf
    try:
        with db.begin_nested():
            conf = PlanDeliveryConfirmation(
                plan_id=plan_id, patient_id=patient_id, clinic_id=clinic_id
            )
            db.add(conf)
            db.flush()
        return conf
    except IntegrityError:
        conf = _find_confirmation(db, plan_id, patient_id)
        if conf is None:
            raise
        return conf


@router.post("/{plan_id}/delivery/opened", response_model=PlanDeliveryActionResponse)
def mark_plan_opened(
    plan_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_patient()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Mark plan as opened by patient."""
    patient, plan = _get_patient_plan(db, plan_id, current_user, clinic_id)
    conf = _get_or_create_confirmation(db, plan_id, patient.id, clinic_id)
    if not conf.opened_at:
        conf.opened_at = datetime.now(timezone.utc)
    db.commit()
    logger.info(f"[DELIVERY] Plan {plan_id} opened by patient {patient.id}")
    return {"status": "opened", "plan_id": plan_id}


@router.get("/{plan_id}/delivery", response_model=PlanDeliveryResponse)
def get_plan_delivery(
    plan_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_patient()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get delivery status for a plan."""
    patient, plan = _get_patient_plan(db, plan_id, current_user, clinic_id)
    conf = _find_confirmation(db, plan_id, patient.id)
    return {
        "plan_id": plan_id,
        "diagnosis": plan.diagnosis,
        "status": plan.status,
        "delivered_at": conf.delivered_at.isoformat() if conf and conf.delivered_at else None,
        "opened_at": conf.opened_at.isoformat() if conf and conf.opened_at else None,
        "acknowledged_at": conf.acknowledged_at.isoformat()
        if conf and conf.acknowledged_at
        else None,
        "read_time_seconds": conf.read_time_seconds if conf else None,
    }


@router.post("/{plan_id}/delivery/acknowledge", response_model=PlanDeliveryActionResponse)
def acknowledge_plan(
    plan_id: int,
    body: AcknowledgeRequest,
    db: Session = Depends(get_db),
    current_user=Depends(require_patient()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Patient acknowledges they have read and understood the plan."""
    patient, plan = _get_patient_plan(db, plan_id, current_user, clinic_id)
    conf = _get_or_create_confirmation(db, plan_id, patient.id, clinic_id)
    conf.acknowledged_at = datetime.now(timezone.utc)
    if body.read_duration_seconds is not None:
        conf.read_time_seconds = body.read_duration_seconds
    db.commit()
    logger.info(
        f"[DELIVERY] Plan {plan_id} acknowledged by patient {patient.id} (read {body.read_duration_seconds}s)"
    )
    return {"status": "acknowledged", "plan_id": plan_id}
