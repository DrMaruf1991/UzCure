"""Commercial policy endpoints — v7 section 22.

    GET  /api/billing-rules/current              what is in force right now
    GET  /api/billing-rules/at                   what was in force at a moment
    GET  /api/billing-rules/history              every policy that has applied
    POST /api/billing-rules/schedule-change      change the rate from a date

PLATFORM ADMIN ONLY

Commercial policy is not clinic-configurable here, and the reason is narrower
than it looks: `billing_rules` has no row-level security, because the
platform-wide rule every clinic resolves against has `clinic_id = NULL` and a
tenancy filter would hide it from everyone. Tenant isolation therefore is not
protecting this table, so the role check is. `require_admin` means the platform
operator, not a clinic admin.

THERE IS NO UPDATE OR DELETE, DELIBERATELY

A rule is never edited and never removed. Changing policy schedules a successor
from a date; the old rule keeps its rate and its window forever, which is what
makes a past payment still resolve exactly what it resolved when it was made.
An endpoint that could edit a rule in place would quietly undo that, and v7
section 22 names it directly: "Commercial policy changes must not rewrite
historical transactions."
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import require_admin
from app.db.database import get_db
from app.models.billing_rule import RULE_DOCTOR_SUBSCRIPTION_REWARD, RULE_TYPES
from app.services import billing_rules as service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/billing-rules", tags=["Billing Rules"])


class ScheduleChangeIn(BaseModel):
    rule_type: str = RULE_DOCTOR_SUBSCRIPTION_REWARD
    new_rate: Decimal
    effective_from: datetime
    clinic_id: int | None = None
    note: str | None = None


def _as_dict(rule) -> dict | None:
    if rule is None:
        return None
    return {
        "id": rule.id,
        "rule_type": rule.rule_type,
        "clinic_id": rule.clinic_id,
        "rate": str(Decimal(str(rule.rate)).normalize()),
        "currency": rule.currency,
        "calculation_basis": rule.calculation_basis,
        "eligible_plan_types": list(rule.eligible_plan_types or []),
        "excluded_plan_types": list(rule.excluded_plan_types or []),
        "effective_from": rule.effective_from.isoformat() if rule.effective_from else None,
        "effective_to": rule.effective_to.isoformat() if rule.effective_to else None,
        "supersedes_id": rule.supersedes_id,
    }


@router.get("/current")
def get_current(
    rule_type: str = Query(RULE_DOCTOR_SUBSCRIPTION_REWARD),
    clinic_id: int | None = Query(None),
    db: Session = Depends(get_db),
    _admin=Depends(require_admin()),
) -> dict:
    """The policy in force right now, or null if there is none.

    Null is a real answer. The resolver has no default rate, so "no policy" is
    reported rather than papered over with a number.
    """
    rule = service.resolve(
        db, rule_type=rule_type, at=datetime.now(timezone.utc), clinic_id=clinic_id
    )
    return {"rule_type": rule_type, "clinic_id": clinic_id, "rule": _as_dict(rule)}


@router.get("/at")
def get_at(
    at: datetime = Query(..., description="The instant to resolve policy for"),
    rule_type: str = Query(RULE_DOCTOR_SUBSCRIPTION_REWARD),
    clinic_id: int | None = Query(None),
    db: Session = Depends(get_db),
    _admin=Depends(require_admin()),
) -> dict:
    """What was in force at a given moment.

    This is how a past payment is explained: resolve the same instant the
    payment resolved and you get the same rule, whatever has changed since.
    """
    rule = service.resolve(db, rule_type=rule_type, at=at, clinic_id=clinic_id)
    return {"rule_type": rule_type, "at": at.isoformat(), "rule": _as_dict(rule)}


@router.get("/history")
def get_history(
    rule_type: str = Query(RULE_DOCTOR_SUBSCRIPTION_REWARD),
    clinic_id: int | None = Query(None),
    db: Session = Depends(get_db),
    _admin=Depends(require_admin()),
) -> dict:
    """Every policy that has applied, in the order it applied.

    The financial audit trail v7 asks for: what the rate was, from when, who set
    it, and what it replaced.
    """
    rows = service.history(db, rule_type=rule_type, clinic_id=clinic_id)
    return {"rule_type": rule_type, "clinic_id": clinic_id, "total": len(rows), "rules": rows}


@router.post("/schedule-change", status_code=201)
def schedule_change(
    body: ScheduleChangeIn,
    db: Session = Depends(get_db),
    admin=Depends(require_admin()),
) -> dict:
    """Change the rate from a date, leaving every earlier period untouched.

    Closes the incumbent at the changeover instant and inserts a successor.
    Nothing that already happened moves.
    """
    if body.rule_type not in RULE_TYPES:
        raise HTTPException(status_code=400, detail=f"unknown rule type {body.rule_type!r}")
    try:
        successor = service.schedule_change(
            db,
            rule_type=body.rule_type,
            new_rate=body.new_rate,
            effective_from=body.effective_from,
            clinic_id=body.clinic_id,
            created_by_user_id=admin.id,
            note=body.note,
        )
    except service.BillingRuleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    logger.info(
        "billing_policy_changed rule_type=%s clinic_id=%s from=%s rate=%s by=%s",
        body.rule_type,
        body.clinic_id,
        body.effective_from.isoformat(),
        body.new_rate,
        admin.id,
    )
    return {"rule": _as_dict(successor)}
