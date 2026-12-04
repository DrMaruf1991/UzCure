"""
Internal / admin-only subscription reward calculation hook.

Call after subscription activation (or from payment webhook integration).
Public unauthenticated webhooks are intentionally NOT exposed here.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import require_admin
from app.db.database import get_db
from app.services.admin_audit import record_admin_action
from app.models.user import User
from app.services.doctor_rewards_service import (
    SubscriptionMemberInput,
    SubscriptionRewardEvent,
    process_subscription_reward_event,
)
from app.services.financial_notifications import notify_subscription_attributed

router = APIRouter()


class RewardCalcMemberIn(BaseModel):
    patient_id: int = Field(..., ge=1)
    subscription_member_id: Optional[str] = Field(default=None, max_length=64)
    is_active: bool = True


class RewardCalcRequest(BaseModel):
    clinic_id: int = Field(..., ge=1)
    patient_id: int = Field(..., ge=1)
    subscription_reference: str = Field(..., min_length=1, max_length=120)
    subscription_period_start: datetime
    subscription_period_end: datetime
    gross_subscription_amount: Decimal = Field(..., ge=0)
    currency: str = Field(default="UZS", max_length=8)
    subscription_is_active: bool = True
    compliance_passed: bool = True
    clinic_allows_doctor_rewards: bool = True
    subscription_id: Optional[int] = None
    plan_type: Optional[str] = Field(default=None, max_length=40)
    is_reward_eligible: bool = True
    subscription_members: Optional[list[RewardCalcMemberIn]] = None
    event_type: str = Field(default="payment", max_length=32)
    discount_amount: Optional[Decimal] = None
    refund_amount: Optional[Decimal] = None
    chargeback_amount: Optional[Decimal] = None
    tax_amount: Optional[Decimal] = None
    processor_fee: Optional[Decimal] = None
    collected_amount: Optional[Decimal] = None
    deduct_tax_and_fees_from_net: bool = False


class RewardCalcLedgerItem(BaseModel):
    ledger_id: int
    idempotency_key: str
    calculated_reward_amount: str
    eligibility_status: str
    payout_status: str


class RewardCalcResponse(BaseModel):
    items: list[RewardCalcLedgerItem]


@router.post("/subscriptions/reward-calc", response_model=RewardCalcResponse)
def internal_subscription_reward_calc(
    body: RewardCalcRequest,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin()),
):
    """
    Placeholder / integration endpoint for payment webhooks (admin auth required).

    Production payment processors should call a similar authenticated internal route
    from the backend worker — never expose this without strong auth.
    """
    if body.subscription_period_end <= body.subscription_period_start:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="subscription_period_end must be after subscription_period_start",
        )
    members: Optional[list[SubscriptionMemberInput]] = None
    if body.subscription_members:
        members = [
            SubscriptionMemberInput(
                patient_id=m.patient_id,
                subscription_member_id=m.subscription_member_id,
                is_active=m.is_active,
            )
            for m in body.subscription_members
        ]
    event = SubscriptionRewardEvent(
        clinic_id=body.clinic_id,
        patient_id=body.patient_id,
        subscription_reference=body.subscription_reference,
        subscription_period_start=body.subscription_period_start,
        subscription_period_end=body.subscription_period_end,
        gross_subscription_amount=body.gross_subscription_amount,
        currency=body.currency,
        subscription_is_active=body.subscription_is_active,
        compliance_passed=body.compliance_passed,
        clinic_allows_doctor_rewards=body.clinic_allows_doctor_rewards,
        subscription_id=body.subscription_id,
        plan_type=body.plan_type,
        is_reward_eligible=body.is_reward_eligible,
        subscription_members=members,
        event_type=body.event_type,
        discount_amount=body.discount_amount,
        refund_amount=body.refund_amount,
        chargeback_amount=body.chargeback_amount,
        tax_amount=body.tax_amount,
        processor_fee=body.processor_fee,
        collected_amount=body.collected_amount,
        deduct_tax_and_fees_from_net=body.deduct_tax_and_fees_from_net,
    )
    try:
        rows = process_subscription_reward_event(db, event)
        # §16 "Notifications to Doctor": announce a NEW eligible attribution.
        # Emitted here rather than inside `process_subscription_reward_event`
        # because that function is the pure calculation and is called from
        # several paths (refund, family fan-out, exclusion) where the row is
        # not a new attribution at all. Tier 3, so this is a digest-queue
        # write, not a push — money cannot interrupt clinical work.
        #
        # Inside the same transaction as the ledger insert on purpose: if the
        # ledger write rolls back, the notification about it must roll back
        # too, or a doctor is told about a share that does not exist.
        for ledger_row in rows:
            notify_subscription_attributed(db, ledger_row)
        db.commit()
    except ValueError as e:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        ) from e
    items = [
        RewardCalcLedgerItem(
            ledger_id=r.id,
            idempotency_key=r.idempotency_key,
            calculated_reward_amount=str(r.calculated_reward_amount),
            eligibility_status=r.eligibility_status,
            payout_status=r.payout_status,
        )
        for r in rows
    ]
    record_admin_action(
        db,
        actor=_,
        action="calc",
        resource_type="subscription_rewards",
    )
    return RewardCalcResponse(items=items)
