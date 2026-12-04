"""Admin review of doctor reward ledger."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import require_admin
from app.db.database import get_db
from app.models.doctor_reward_ledger import DoctorRewardLedger
from app.models.user import User

router = APIRouter()


class AdminLedgerResponse(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[dict[str, Any]]


@router.get("/rewards/ledger", response_model=AdminLedgerResponse)
def admin_rewards_ledger(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin()),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    total = db.query(func.count(DoctorRewardLedger.id)).scalar() or 0
    rows = (
        db.query(DoctorRewardLedger)
        .order_by(DoctorRewardLedger.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    items = []
    for r in rows:
        items.append(
            {
                "id": r.id,
                "clinic_id": r.clinic_id,
                "doctor_id": r.doctor_id,
                "patient_id": r.patient_id,
                "subscription_reference": r.subscription_reference,
                "subscription_member_id": r.subscription_member_id,
                "plan_type": r.plan_type,
                "event_type": r.event_type,
                "gross_subscription_amount": str(r.gross_subscription_amount),
                "net_eligible_subscription_revenue": str(r.net_eligible_subscription_revenue)
                if r.net_eligible_subscription_revenue is not None
                else None,
                "allocated_patient_revenue": str(r.allocated_patient_revenue)
                if r.allocated_patient_revenue is not None
                else None,
                "currency": r.currency,
                "calculated_reward_amount": str(r.calculated_reward_amount),
                "eligibility_status": r.eligibility_status,
                "payout_status": r.payout_status,
                "compliance_status": r.compliance_status,
                "excluded_reason": r.excluded_reason,
                "calculation_basis": r.calculation_basis,
                "idempotency_key": r.idempotency_key,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
        )
    return {"total": int(total), "limit": limit, "offset": offset, "items": items}
