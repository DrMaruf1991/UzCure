"""Resolving which commercial policy applied at a given moment (v7 22).

    "Commercial policy changes must not rewrite historical transactions."

Everything here follows from one idea: a transaction resolves the rule in force
AT ITS OWN MOMENT, never the rule in force today. That is what makes a policy
change safe. Nothing that already happened moves, because nothing that already
happened is consulted again.

    resolve(at=March 2026)   ->  the 33% rule, forever
    resolve(at=August 2026)  ->  whatever supersedes it

TWO RULES FOR ONE INSTANT IS THE FAILURE MODE

If two rules of the same scope both cover a moment, "what is the rate" has no
answer, and the payment amount ends up decided by whichever row the database
returned first. So overlaps are refused at write time rather than resolved at
read time -- a conflict that cannot be created never has to be adjudicated.

The one intentional exception is SPECIFICITY: a clinic-scoped rule and a
platform-wide rule may cover the same instant, and the clinic rule wins. That
is not an overlap; it is an override, and it is ordered deterministically.

SEPARATION FROM CLINICAL LOGIC

v7: "Clinical decisions, plan intensity, plan duration, referral decisions,
monitoring, and continuation must NEVER be manipulated to increase financial
reward. Clinical recommendation services must remain technically separated from
incentive calculation."

Nothing in this module may be imported by clinical code. That currently holds
and a guard test freezes it, because the separation is easy to break by
accident and impossible to notice afterwards.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.billing_rule import (
    CALCULATION_BASES,
    RULE_DOCTOR_SUBSCRIPTION_REWARD,
    RULE_TYPES,
    BillingRule,
)

logger = logging.getLogger(__name__)


class BillingRuleError(ValueError):
    """A refused rules operation."""


def _aware(value: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes; window comparisons must not explode."""
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _overlaps(a_from, a_to, b_from, b_to) -> bool:
    """Do two half-open windows [from, to) share any instant?

    Half-open on purpose: a rule ending at midnight and one starting at midnight
    do not overlap, which is what makes a clean changeover expressible.
    """
    a_from, a_to = _aware(a_from), _aware(a_to)
    b_from, b_to = _aware(b_from), _aware(b_to)
    if a_to is not None and a_to <= b_from:
        return False
    if b_to is not None and b_to <= a_from:
        return False
    return True


def create_rule(
    db: Session,
    *,
    rule_type: str,
    calculation_basis: str,
    rate: Decimal,
    effective_from: datetime,
    effective_to: datetime | None = None,
    clinic_id: int | None = None,
    currency: str = "UZS",
    eligible_plan_types: list[str] | None = None,
    excluded_plan_types: list[str] | None = None,
    created_by_user_id: int | None = None,
    supersedes: BillingRule | None = None,
    note: str | None = None,
) -> BillingRule:
    """Record a commercial policy for a window. Refuses to create an ambiguity."""
    if rule_type not in RULE_TYPES:
        raise BillingRuleError(
            f"unknown rule type {rule_type!r}; allowed: {', '.join(sorted(RULE_TYPES))}"
        )
    if calculation_basis not in CALCULATION_BASES:
        raise BillingRuleError(
            f"unknown calculation basis {calculation_basis!r}; "
            "a rate means nothing without saying what it applies to"
        )
    rate = Decimal(str(rate))
    if rate < 0 or rate > 1:
        raise BillingRuleError("a rate must be a fraction between 0 and 1")
    if effective_to is not None and _aware(effective_to) <= _aware(effective_from):
        raise BillingRuleError("a rule window must end after it starts")

    existing = (
        db.query(BillingRule)
        .filter(
            BillingRule.rule_type == rule_type,
            # Same scope only. A clinic rule and a platform rule are allowed to
            # cover the same instant -- that is an override, not an ambiguity.
            BillingRule.clinic_id.is_(None)
            if clinic_id is None
            else BillingRule.clinic_id == clinic_id,
        )
        .all()
    )
    for other in existing:
        if _overlaps(effective_from, effective_to, other.effective_from, other.effective_to):
            raise BillingRuleError(
                f"this window overlaps rule {other.id} "
                f"({other.effective_from} -> {other.effective_to}); "
                "two rules covering one instant leave the rate undecidable"
            )

    row = BillingRule(
        rule_type=rule_type,
        clinic_id=clinic_id,
        calculation_basis=calculation_basis,
        rate=rate,
        currency=currency,
        eligible_plan_types=eligible_plan_types or [],
        excluded_plan_types=excluded_plan_types or [],
        effective_from=effective_from,
        effective_to=effective_to,
        created_by_user_id=created_by_user_id,
        supersedes_id=supersedes.id if supersedes is not None else None,
        note=note,
    )
    db.add(row)
    db.flush()
    return row


def resolve(
    db: Session, *, rule_type: str, at: datetime, clinic_id: int | None = None
) -> BillingRule | None:
    """The rule in force at `at`, or None if commercial policy is silent.

    Returns None rather than a default. A hardcoded fallback rate is the exact
    thing this module exists to remove, and silently paying 33% because no
    policy was configured would put money on a guess.
    """
    at = _aware(at)
    candidates = (
        db.query(BillingRule)
        .filter(
            BillingRule.rule_type == rule_type,
            BillingRule.effective_from <= at,
            or_(BillingRule.effective_to.is_(None), BillingRule.effective_to > at),
            or_(BillingRule.clinic_id.is_(None), BillingRule.clinic_id == clinic_id)
            if clinic_id is not None
            else BillingRule.clinic_id.is_(None),
        )
        .all()
    )
    if not candidates:
        return None

    # A clinic's own rule beats the platform default. Ordering is explicit
    # rather than left to the database, so the answer cannot change with a
    # query plan.
    candidates.sort(key=lambda r: (0 if r.clinic_id is not None else 1, -r.id))
    return candidates[0]


def resolve_reward_rate(
    db: Session, *, at: datetime, clinic_id: int | None = None
) -> tuple[Decimal, BillingRule] | tuple[None, None]:
    """The doctor reward rate in force at `at`, with the rule that set it.

    The rule comes back alongside the rate so the caller can record WHICH policy
    produced a payment. A ledger row that stores only the number cannot answer
    "under what rule was this calculated" once several have existed.
    """
    rule = resolve(db, rule_type=RULE_DOCTOR_SUBSCRIPTION_REWARD, at=at, clinic_id=clinic_id)
    if rule is None:
        return None, None
    return Decimal(str(rule.rate)), rule


def schedule_change(
    db: Session,
    *,
    rule_type: str,
    new_rate: Decimal,
    effective_from: datetime,
    clinic_id: int | None = None,
    calculation_basis: str | None = None,
    created_by_user_id: int | None = None,
    note: str | None = None,
) -> BillingRule:
    """Change policy from a date, leaving everything before it untouched.

    Closes the rule currently in force at the changeover instant and inserts a
    successor starting there. The old row keeps its rate and its window, so any
    transaction that already resolved it resolves it identically forever.

    Scheduling a change for a FUTURE date is the normal case and changes nothing
    about today.
    """
    effective_from = _aware(effective_from)
    current = resolve(db, rule_type=rule_type, at=effective_from, clinic_id=clinic_id)

    if current is not None and current.clinic_id == clinic_id:
        if _aware(current.effective_from) >= effective_from:
            raise BillingRuleError(
                "a change cannot start before the rule it replaces; "
                "that would leave the earlier period with no policy"
            )
        # Close the incumbent AT the changeover instant. Its window is
        # half-open, so this does not remove the instant from the old rule's
        # coverage of anything earlier.
        current.effective_to = effective_from
        db.flush()

    successor = create_rule(
        db,
        rule_type=rule_type,
        clinic_id=clinic_id,
        calculation_basis=(
            calculation_basis or (current.calculation_basis if current is not None else None)
        ),
        rate=new_rate,
        currency=current.currency if current is not None else "UZS",
        eligible_plan_types=list(current.eligible_plan_types or []) if current else [],
        excluded_plan_types=list(current.excluded_plan_types or []) if current else [],
        effective_from=effective_from,
        effective_to=None,
        created_by_user_id=created_by_user_id,
        supersedes=current,
        note=note,
    )
    logger.info(
        "billing_policy_scheduled rule_type=%s clinic_id=%s from=%s rate=%s supersedes=%s",
        rule_type,
        clinic_id,
        effective_from.isoformat(),
        new_rate,
        current.id if current is not None else None,
    )
    return successor


def history(db: Session, *, rule_type: str, clinic_id: int | None = None) -> list[dict]:
    """Every policy that has applied, in the order it applied.

    This is the financial audit trail v7 asks for: what the rate was, when, who
    set it, and what it replaced.
    """
    rows = (
        db.query(BillingRule)
        .filter(
            BillingRule.rule_type == rule_type,
            BillingRule.clinic_id.is_(None)
            if clinic_id is None
            else BillingRule.clinic_id == clinic_id,
        )
        .order_by(BillingRule.effective_from.asc())
        .all()
    )
    return [
        {
            "id": r.id,
            "rule_type": r.rule_type,
            "clinic_id": r.clinic_id,
            # Normalised so a rate renders identically whether the row was
            # just written or read back from the database.
            "rate": str(Decimal(str(r.rate)).normalize()),
            "currency": r.currency,
            "calculation_basis": r.calculation_basis,
            "eligible_plan_types": list(r.eligible_plan_types or []),
            "excluded_plan_types": list(r.excluded_plan_types or []),
            "effective_from": r.effective_from.isoformat() if r.effective_from else None,
            "effective_to": r.effective_to.isoformat() if r.effective_to else None,
            "supersedes_id": r.supersedes_id,
            "created_by_user_id": r.created_by_user_id,
            "note": r.note,
        }
        for r in rows
    ]
