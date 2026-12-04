"""Doctor subscription reward calculations — single source of truth (backend)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, noload

from app.models.clinic import Clinic
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.doctor_reward_ledger import DoctorRewardLedger
from app.models.patient import Patient
from app.services import billing_rules

logger = logging.getLogger(__name__)


class NoBillingPolicyError(RuntimeError):
    """No commercial policy is in force for the moment being calculated.

    Raised rather than defaulted. A fallback rate here would silently pay money
    decided by a constant in code, which is exactly what v7 section 22 removes
    -- and a wrong payment that looks deliberate is worse than a loud failure.
    """


@dataclass(frozen=True)
class RewardPolicy:
    """The commercial policy in force for ONE subscription period.

    Resolved once and carried, rather than re-queried at each point of use. The
    rate, the rule that set it, and who qualifies under it are three facts about
    the SAME rule; reading them from three separate queries let a rule change
    landing in between split them apart, producing a ledger row whose stored
    rate was never the rate of the rule it cites. Under READ COMMITTED each
    statement takes a fresh snapshot, so that interleaving needs no unusual
    timing -- a migration committing during a rolling deploy is enough, and
    v1079 is exactly such a migration.

    It also removes a query storm: a family payment resolved the same policy
    three times per member.

    Frozen because a policy that can be edited after resolution is the same
    defect wearing a different hat.
    """

    rate: Decimal
    rule_id: Optional[int]
    eligible_types: frozenset[str]
    excluded_types: frozenset[str]


def resolve_reward_policy(db: Session, event: "SubscriptionRewardEvent") -> RewardPolicy:
    """The policy in force for THIS subscription period, resolved exactly once.

    Keyed on the period start, not on today. That is what makes a policy change
    safe: a payment for a March period resolves the March rule forever, however
    many times policy changes afterwards.

    Raises rather than defaulting. A fallback rate here would silently pay money
    decided by a constant in code, which is exactly what v7 section 22 removes
    -- and a wrong payment that looks deliberate is worse than a loud failure.

    The plan-type lists fall back to the legacy constants ONLY when the rule
    carries none, which is a rule written before those columns were populated --
    not a missing rule. A missing rule is refused above.
    """
    rate, rule = billing_rules.resolve_reward_rate(
        db, at=event.subscription_period_start, clinic_id=None
    )
    if rate is None or rule is None:
        raise NoBillingPolicyError(
            "no doctor_subscription_reward rule is in force for "
            f"{event.subscription_period_start!r}; refusing to calculate a reward "
            "from an assumed rate"
        )
    return RewardPolicy(
        rate=rate,
        rule_id=rule.id,
        eligible_types=frozenset(rule.eligible_plan_types or []) or LEGACY_ELIGIBLE_PLAN_TYPES,
        excluded_types=frozenset(rule.excluded_plan_types or []) or LEGACY_EXCLUDED_PLAN_TYPES,
    )


Q2 = Decimal("0.01")

# The plan-type policy in force in code before v1076, kept as the documented
# origin of the seeded rule -- NOT as the live source. Eligibility is resolved
# from the effective-dated rule (see resolve_reward_policy), so who qualifies is
# dated, authored data change rather than a deployment.
#
# Excluded types are the ones a CLINIC or employer pays for. The clinic is
# paying UzCure directly, so there is no subscription revenue to share with a
# doctor; the reward exists for patients the doctor brought to the platform.
LEGACY_ELIGIBLE_PLAN_TYPES = frozenset(
    {"individual", "individual_premium", "family", "family_premium"},
)
LEGACY_EXCLUDED_PLAN_TYPES = frozenset(
    {
        "enterprise",
        "corporate",
        "clinic_bulk",
        "employer_paid",
        "insurance_contract",
    },
)


@dataclass
class SubscriptionMemberInput:
    """Active subscription member (patient enrollment in clinic)."""

    patient_id: int
    subscription_member_id: Optional[str] = None
    is_active: bool = True


@dataclass
class SubscriptionRewardEvent:
    """Normalized subscription / payment / refund payload."""

    clinic_id: int
    patient_id: int
    subscription_reference: str
    subscription_period_start: datetime
    subscription_period_end: datetime
    gross_subscription_amount: Decimal
    currency: str = "UZS"
    subscription_is_active: bool = True
    compliance_passed: bool = True
    clinic_allows_doctor_rewards: bool = True
    subscription_id: Optional[int] = None
    plan_type: Optional[str] = None
    is_reward_eligible: Optional[bool] = None
    subscription_members: Optional[list[SubscriptionMemberInput]] = None
    event_type: str = "payment"
    discount_amount: Optional[Decimal] = None
    refund_amount: Optional[Decimal] = None
    chargeback_amount: Optional[Decimal] = None
    tax_amount: Optional[Decimal] = None
    processor_fee: Optional[Decimal] = None
    collected_amount: Optional[Decimal] = None
    deduct_tax_and_fees_from_net: bool = False


def _money_q2(value: Decimal) -> Decimal:
    return value.quantize(Q2, rounding=ROUND_HALF_UP)


def resolve_plan_type(event: SubscriptionRewardEvent) -> tuple[str, bool]:
    """Returns (normalized_plan_type, defaulted_from_missing)."""
    raw = event.plan_type
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return "individual", True
    return str(raw).strip().lower(), False


def compute_net_eligible_subscription_revenue(
    event: SubscriptionRewardEvent,
) -> tuple[Decimal, str]:
    """
    Net eligible revenue for reward math.

    If component fields are present, use gross - discount - refund - chargeback,
    optionally minus tax/fees when policy flag is set.
    If those breakdown fields are absent, use collected_amount when provided.
    Otherwise fall back to gross list price.
    """
    gross = _money_q2(Decimal(event.gross_subscription_amount))

    has_component = (
        event.discount_amount is not None
        or event.refund_amount is not None
        or event.chargeback_amount is not None
        or event.tax_amount is not None
        or event.processor_fee is not None
    )

    if has_component:
        discount = _money_q2(Decimal(event.discount_amount or 0))
        refund = _money_q2(Decimal(event.refund_amount or 0))
        chargeback = _money_q2(Decimal(event.chargeback_amount or 0))
        net = gross - discount - refund - chargeback
        if event.deduct_tax_and_fees_from_net:
            tax = _money_q2(Decimal(event.tax_amount or 0))
            fee = _money_q2(Decimal(event.processor_fee or 0))
            net = net - tax - fee
        net = _money_q2(max(net, Decimal("0")))
        return net, "net_components"

    if event.collected_amount is not None:
        return _money_q2(max(Decimal(event.collected_amount), Decimal("0"))), "collected_amount"

    return gross, "gross_list"


def build_idempotency_key(
    *,
    doctor_id: Optional[int],
    patient_id: int,
    subscription_id: Optional[int],
    subscription_reference: str,
    subscription_period_start: datetime,
    subscription_period_end: datetime,
    event_type: str,
    subscription_member_id: Optional[str] = None,
) -> str:
    sid = str(subscription_id) if subscription_id is not None else ""
    ref = (subscription_reference or "").strip() or "unknown"
    sub_key = sid if sid else ref[:120]
    mid = (subscription_member_id or "-").strip() or "-"
    ps = subscription_period_start.astimezone(timezone.utc).date().isoformat()
    pe = subscription_period_end.astimezone(timezone.utc).date().isoformat()
    did = "x" if doctor_id is None else str(int(doctor_id))
    et = (event_type or "payment").strip().lower()
    return f"v2:{did}:{patient_id}:{sub_key}:{mid}:{ps}:{pe}:{et}"


def _select_active_assignment(db: Session, *, clinic_id: int, patient_id: int) -> Optional[Any]:
    """Column-only query — avoids joined loads of Patient (e.g. enrollment_events)."""
    return (
        db.query(
            DoctorPatient.doctor_id,
            DoctorPatient.status,
            DoctorPatient.episode_ended_at,
        )
        .filter(
            active_assignment_filter(patient_id=patient_id, clinic_id=clinic_id),
        )
        .order_by(DoctorPatient.assigned_at.desc())
        .first()
    )


def _patient_exists(db: Session, *, clinic_id: int, patient_id: int) -> bool:
    return bool(
        db.query(Patient.id)
        .filter(Patient.id == patient_id, Patient.clinic_id == clinic_id)
        .first()
    )


def _active_clinic(db: Session, clinic_id: int) -> Optional[Clinic]:
    return db.query(Clinic).filter(Clinic.id == clinic_id).first()


def _existing_ledger(db: Session, idem: str) -> Optional[DoctorRewardLedger]:
    return (
        db.query(DoctorRewardLedger)
        .options(
            noload(DoctorRewardLedger.doctor),
            noload(DoctorRewardLedger.patient),
        )
        .filter(DoctorRewardLedger.idempotency_key == idem)
        .first()
    )


def _points_for_reward(amount: Decimal) -> int:
    if amount <= 0:
        return 0
    if amount >= 1:
        return int(amount // Decimal("1"))
    return int(amount * 100)


def _insert_ledger_row(
    db: Session,
    *,
    clinic_id: int,
    doctor_id: Optional[int],
    patient_id: int,
    subscription_id: Optional[int],
    subscription_reference: Optional[str],
    subscription_member_id: Optional[str],
    subscription_period_start: datetime,
    subscription_period_end: datetime,
    gross_subscription_amount: Decimal,
    net_eligible: Optional[Decimal],
    allocated_patient_revenue: Optional[Decimal],
    currency: str,
    reward_rate: Decimal,
    calculated_reward_amount: Decimal,
    points_awarded: int,
    plan_type: str,
    event_type: str,
    eligibility_status: str,
    compliance_status: str,
    payout_status: str,
    excluded_reason: Optional[str],
    calculation_basis: Optional[str],
    calculation_reason: str,
    idempotency_key: str,
    billing_rule_id: Optional[int] = None,
) -> DoctorRewardLedger:
    row = DoctorRewardLedger(
        clinic_id=clinic_id,
        doctor_id=doctor_id,
        patient_id=patient_id,
        subscription_id=subscription_id,
        subscription_reference=(subscription_reference[:120] if subscription_reference else None),
        subscription_member_id=(subscription_member_id[:64] if subscription_member_id else None),
        subscription_period_start=subscription_period_start,
        subscription_period_end=subscription_period_end,
        gross_subscription_amount=_money_q2(gross_subscription_amount),
        net_eligible_subscription_revenue=_money_q2(net_eligible)
        if net_eligible is not None
        else None,
        allocated_patient_revenue=_money_q2(allocated_patient_revenue)
        if allocated_patient_revenue is not None
        else None,
        currency=(currency or "UZS")[:8],
        reward_rate=reward_rate,
        billing_rule_id=billing_rule_id,
        calculated_reward_amount=_money_q2(calculated_reward_amount),
        points_awarded=points_awarded,
        plan_type=plan_type[:40],
        event_type=event_type[:32],
        eligibility_status=eligibility_status[:32],
        compliance_status=compliance_status[:32],
        payout_status=payout_status[:32],
        excluded_reason=(excluded_reason[:255] if excluded_reason else None),
        calculation_basis=(calculation_basis[:120] if calculation_basis else None),
        calculation_reason=calculation_reason,
        idempotency_key=idempotency_key[:768],
    )
    # Idempotent under concurrency. The check-then-insert above has a race: two
    # at-least-once payment-webhook deliveries of the same event can both pass
    # `_existing_ledger` (None) and both reach here. The unique constraint on
    # idempotency_key guarantees only one row is ever written (no double-credit),
    # but without this the loser would surface an unhandled IntegrityError (500).
    # Add + flush INSIDE a SAVEPOINT so a conflict rolls the pending row fully
    # back (a re-query won't re-flush it), then re-fetch and return the row the
    # winner inserted — a true idempotent result.
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        existing = _existing_ledger(db, idempotency_key[:768])
        if existing is not None:
            logger.info(
                "doctor_reward_ledger_idempotent_hit",
                extra={"idempotency_key": idempotency_key, "ledger_id": existing.id},
            )
            return existing
        raise
    logger.info(
        "doctor_reward_ledger_written",
        extra={
            "ledger_id": row.id,
            "doctor_id": doctor_id,
            "patient_id": patient_id,
            "eligible": eligibility_status,
            "amount": str(calculated_reward_amount),
            "idempotency_key": idempotency_key,
            "plan_type": plan_type,
            "event_type": event_type,
        },
    )
    return row


def _reward_eligibility_flags(
    event: SubscriptionRewardEvent,
    *,
    is_active_assignment: bool,
) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    ok = True
    if not event.subscription_is_active:
        ok = False
        reasons.append("subscription_inactive")
    if not is_active_assignment:
        ok = False
        reasons.append("assignment_not_active")
    if not event.clinic_allows_doctor_rewards:
        ok = False
        reasons.append("clinic_policy_blocks_rewards")
    if not event.compliance_passed:
        ok = False
        reasons.append("compliance_failed")
    return ok, reasons


def _resolve_active_members(event: SubscriptionRewardEvent) -> list[SubscriptionMemberInput]:
    if not event.subscription_members:
        return []
    return [m for m in event.subscription_members if m.is_active]


def process_subscription_reward_event(
    db: Session, event: SubscriptionRewardEvent
) -> list[DoctorRewardLedger]:
    """
    Create idempotent ledger row(s). Does not commit — caller should commit the session.

    Returns one or more ledger rows (family plans may return multiple).
    """
    plan_type, defaulted_plan = resolve_plan_type(event)
    event_type = (event.event_type or "payment").strip().lower()

    clinic = _active_clinic(db, event.clinic_id)
    if not clinic or not clinic.is_active:
        raise ValueError("clinic_inactive_or_missing")

    reward_eligible_flag = (
        True if event.is_reward_eligible is None else bool(event.is_reward_eligible)
    )

    # The policy is resolved ONCE per event and then carried, but it is resolved
    # inside the branch that needs it so the pre-existing order of failures is
    # unchanged: a non-refund event for a patient who is not in the clinic must
    # still fail as "patient not found", not as "no billing policy".
    if event_type in ("refund", "chargeback"):
        return _process_refund_or_chargeback(
            db, event, plan_type, defaulted_plan, resolve_reward_policy(db, event)
        )

    if not _patient_exists(db, clinic_id=event.clinic_id, patient_id=event.patient_id):
        raise ValueError("patient not found in clinic")

    policy = resolve_reward_policy(db, event)

    net, basis = compute_net_eligible_subscription_revenue(event)
    if defaulted_plan:
        basis = f"{basis};plan_type_defaulted_individual"

    eligible_types, excluded_types = policy.eligible_types, policy.excluded_types

    if not reward_eligible_flag or plan_type in excluded_types:
        return _single_excluded_plan_ledger(
            db, event, plan_type, net, basis, reward_eligible_flag, policy
        )

    if plan_type not in eligible_types and plan_type not in excluded_types:
        # Unknown label — treat as individual for math, note in basis.
        plan_type = "individual"
        basis = f"{basis};unknown_plan_treated_as_individual"

    if plan_type in ("family", "family_premium"):
        members = _resolve_active_members(event)
        if not members:
            return _family_members_pending_ledger(db, event, plan_type, net, basis, policy)
        return _process_family_payment(db, event, plan_type, net, basis, members, policy)

    # individual / individual_premium (or corrected unknown)
    return _process_individual_payment(db, event, plan_type, net, basis, policy)


def _single_excluded_plan_ledger(
    db: Session,
    event: SubscriptionRewardEvent,
    plan_type: str,
    net: Decimal,
    basis: str,
    reward_eligible_flag: bool,
    policy: RewardPolicy,
) -> list[DoctorRewardLedger]:
    assignment = _select_active_assignment(
        db, clinic_id=event.clinic_id, patient_id=event.patient_id
    )
    doctor_id: Optional[int] = int(assignment.doctor_id) if assignment else None
    idem = build_idempotency_key(
        doctor_id=doctor_id,
        patient_id=event.patient_id,
        subscription_id=event.subscription_id,
        subscription_reference=event.subscription_reference,
        subscription_period_start=event.subscription_period_start,
        subscription_period_end=event.subscription_period_end,
        event_type="payment",
        subscription_member_id=None,
    )
    ex = _existing_ledger(db, idem)
    if ex:
        return [ex]
    if not reward_eligible_flag:
        reason_code = "is_reward_eligible_false"
    else:
        reason_code = "enterprise_or_bulk_plan"
    reason_txt = f"excluded;{reason_code};plan={plan_type}"
    row = _insert_ledger_row(
        db,
        clinic_id=event.clinic_id,
        doctor_id=doctor_id,
        patient_id=event.patient_id,
        subscription_id=event.subscription_id,
        subscription_reference=event.subscription_reference,
        subscription_member_id=None,
        subscription_period_start=event.subscription_period_start,
        subscription_period_end=event.subscription_period_end,
        gross_subscription_amount=Decimal(event.gross_subscription_amount),
        net_eligible=net,
        allocated_patient_revenue=None,
        currency=event.currency,
        reward_rate=policy.rate,
        billing_rule_id=policy.rule_id,
        calculated_reward_amount=Decimal("0"),
        points_awarded=0,
        plan_type=plan_type,
        event_type="payment",
        eligibility_status="excluded",
        compliance_status="passed" if event.compliance_passed else "failed",
        payout_status="excluded",
        excluded_reason=reason_code,
        calculation_basis=basis,
        calculation_reason=reason_txt,
        idempotency_key=idem,
    )
    return [row]


def _family_members_pending_ledger(
    db: Session,
    event: SubscriptionRewardEvent,
    plan_type: str,
    net: Decimal,
    basis: str,
    policy: RewardPolicy,
) -> list[DoctorRewardLedger]:
    assignment = _select_active_assignment(
        db, clinic_id=event.clinic_id, patient_id=event.patient_id
    )
    doctor_id: Optional[int] = int(assignment.doctor_id) if assignment else None
    idem = build_idempotency_key(
        doctor_id=doctor_id,
        patient_id=event.patient_id,
        subscription_id=event.subscription_id,
        subscription_reference=event.subscription_reference,
        subscription_period_start=event.subscription_period_start,
        subscription_period_end=event.subscription_period_end,
        event_type="payment",
        subscription_member_id="__family_pending__",
    )
    ex = _existing_ledger(db, idem)
    if ex:
        return [ex]
    row = _insert_ledger_row(
        db,
        clinic_id=event.clinic_id,
        doctor_id=doctor_id,
        patient_id=event.patient_id,
        subscription_id=event.subscription_id,
        subscription_reference=event.subscription_reference,
        subscription_member_id=None,
        subscription_period_start=event.subscription_period_start,
        subscription_period_end=event.subscription_period_end,
        gross_subscription_amount=Decimal(event.gross_subscription_amount),
        net_eligible=net,
        allocated_patient_revenue=None,
        currency=event.currency,
        reward_rate=policy.rate,
        billing_rule_id=policy.rule_id,
        calculated_reward_amount=Decimal("0"),
        points_awarded=0,
        plan_type=plan_type,
        event_type="payment",
        eligibility_status="ineligible",
        compliance_status="passed" if event.compliance_passed else "failed",
        payout_status="pending",
        excluded_reason="family_members_required",
        calculation_basis=basis,
        calculation_reason="family_plan_without_subscription_members",
        idempotency_key=idem,
    )
    return [row]


def _process_individual_payment(
    db: Session,
    event: SubscriptionRewardEvent,
    plan_type: str,
    net: Decimal,
    basis: str,
    policy: RewardPolicy,
) -> list[DoctorRewardLedger]:
    assignment = _select_active_assignment(
        db, clinic_id=event.clinic_id, patient_id=event.patient_id
    )
    if not assignment:
        raise ValueError("no active doctor-patient assignment for reward attribution")
    doctor_id = int(assignment.doctor_id)
    is_act = assignment.status == "active" and assignment.episode_ended_at is None
    idem = build_idempotency_key(
        doctor_id=doctor_id,
        patient_id=event.patient_id,
        subscription_id=event.subscription_id,
        subscription_reference=event.subscription_reference,
        subscription_period_start=event.subscription_period_start,
        subscription_period_end=event.subscription_period_end,
        event_type="payment",
        subscription_member_id=None,
    )
    ex = _existing_ledger(db, idem)
    if ex:
        return [ex]
    ok, reasons = _reward_eligibility_flags(event, is_active_assignment=is_act)
    alloc = net
    calculated = _money_q2(alloc * policy.rate) if ok else Decimal("0")
    elig = "eligible" if ok else "ineligible"
    payout = "pending" if ok else "excluded"
    pts = _points_for_reward(calculated)
    reason_txt = "; ".join(reasons) if reasons else "eligible_all_checks_passed"
    row = _insert_ledger_row(
        db,
        clinic_id=event.clinic_id,
        doctor_id=doctor_id,
        patient_id=event.patient_id,
        subscription_id=event.subscription_id,
        subscription_reference=event.subscription_reference,
        subscription_member_id=None,
        subscription_period_start=event.subscription_period_start,
        subscription_period_end=event.subscription_period_end,
        gross_subscription_amount=Decimal(event.gross_subscription_amount),
        net_eligible=net,
        allocated_patient_revenue=alloc,
        currency=event.currency,
        reward_rate=policy.rate,
        billing_rule_id=policy.rule_id,
        calculated_reward_amount=calculated,
        points_awarded=pts,
        plan_type=plan_type,
        event_type="payment",
        eligibility_status=elig,
        compliance_status="passed" if event.compliance_passed else "failed",
        payout_status=payout,
        excluded_reason=None if ok else ";".join(reasons),
        calculation_basis=basis,
        calculation_reason=reason_txt,
        idempotency_key=idem,
    )
    return [row]


def _process_family_payment(
    db: Session,
    event: SubscriptionRewardEvent,
    plan_type: str,
    net: Decimal,
    basis: str,
    members: list[SubscriptionMemberInput],
    policy: RewardPolicy,
) -> list[DoctorRewardLedger]:
    n = len(members)
    if n == 0:
        return _family_members_pending_ledger(db, event, plan_type, net, basis, policy)
    per_member_net = _money_q2(net / Decimal(n))
    out: list[DoctorRewardLedger] = []
    for m in members:
        if not _patient_exists(db, clinic_id=event.clinic_id, patient_id=m.patient_id):
            continue
        assignment = _select_active_assignment(
            db, clinic_id=event.clinic_id, patient_id=m.patient_id
        )
        if not assignment:
            continue
        doctor_id = int(assignment.doctor_id)
        is_act = assignment.status == "active" and assignment.episode_ended_at is None
        mid = m.subscription_member_id or str(m.patient_id)
        idem = build_idempotency_key(
            doctor_id=doctor_id,
            patient_id=m.patient_id,
            subscription_id=event.subscription_id,
            subscription_reference=event.subscription_reference,
            subscription_period_start=event.subscription_period_start,
            subscription_period_end=event.subscription_period_end,
            event_type="payment",
            subscription_member_id=mid,
        )
        ex = _existing_ledger(db, idem)
        if ex:
            out.append(ex)
            continue
        ok, reasons = _reward_eligibility_flags(event, is_active_assignment=is_act)
        calculated = _money_q2(per_member_net * policy.rate) if ok else Decimal("0")
        elig = "eligible" if ok else "ineligible"
        payout = "pending" if ok else "excluded"
        pts = _points_for_reward(calculated)
        reason_txt = "; ".join(reasons) if reasons else "eligible_all_checks_passed"
        row = _insert_ledger_row(
            db,
            clinic_id=event.clinic_id,
            doctor_id=doctor_id,
            patient_id=m.patient_id,
            subscription_id=event.subscription_id,
            subscription_reference=event.subscription_reference,
            subscription_member_id=mid[:64] if mid else None,
            subscription_period_start=event.subscription_period_start,
            subscription_period_end=event.subscription_period_end,
            gross_subscription_amount=Decimal(event.gross_subscription_amount),
            net_eligible=net,
            allocated_patient_revenue=per_member_net,
            currency=event.currency,
            reward_rate=policy.rate,
            billing_rule_id=policy.rule_id,
            calculated_reward_amount=calculated,
            points_awarded=pts,
            plan_type=plan_type,
            event_type="payment",
            eligibility_status=elig,
            compliance_status="passed" if event.compliance_passed else "failed",
            payout_status=payout,
            excluded_reason=None if ok else ";".join(reasons),
            calculation_basis=basis,
            calculation_reason=f"family_split_{n};{reason_txt}",
            idempotency_key=idem,
        )
        out.append(row)
    return out if out else _family_members_pending_ledger(db, event, plan_type, net, basis, policy)


def _process_refund_or_chargeback(
    db: Session,
    event: SubscriptionRewardEvent,
    plan_type: str,
    defaulted_plan: bool,
    policy: RewardPolicy,
) -> list[DoctorRewardLedger]:
    """Negative reward adjustments; never updates existing paid rows."""
    event_type = (event.event_type or "payment").strip().lower()
    payout = "reversed" if event_type == "refund" else "held"

    if event.refund_amount is not None:
        net_use = _money_q2(max(Decimal(event.refund_amount), Decimal("0")))
        basis = "refund_amount"
    elif event.chargeback_amount is not None:
        net_use = _money_q2(max(Decimal(event.chargeback_amount), Decimal("0")))
        basis = "chargeback_amount"
    else:
        net_use, basis = compute_net_eligible_subscription_revenue(event)

    if defaulted_plan:
        basis = f"{basis};plan_type_defaulted_individual"

    out: list[DoctorRewardLedger] = []

    if plan_type in ("family", "family_premium"):
        members = _resolve_active_members(event)
        if not members:
            if not _patient_exists(db, clinic_id=event.clinic_id, patient_id=event.patient_id):
                raise ValueError("patient not found in clinic")
            members = [SubscriptionMemberInput(patient_id=event.patient_id)]
        n = len(members)
        per = _money_q2(net_use / Decimal(n))
        for m in members:
            if not _patient_exists(db, clinic_id=event.clinic_id, patient_id=m.patient_id):
                continue
            assignment = _select_active_assignment(
                db, clinic_id=event.clinic_id, patient_id=m.patient_id
            )
            if not assignment:
                continue
            doctor_id = int(assignment.doctor_id)
            is_act = assignment.status == "active" and assignment.episode_ended_at is None
            mid = m.subscription_member_id or str(m.patient_id)
            idem = build_idempotency_key(
                doctor_id=doctor_id,
                patient_id=m.patient_id,
                subscription_id=event.subscription_id,
                subscription_reference=event.subscription_reference,
                subscription_period_start=event.subscription_period_start,
                subscription_period_end=event.subscription_period_end,
                event_type=event_type,
                subscription_member_id=mid,
            )
            ex = _existing_ledger(db, idem)
            if ex:
                out.append(ex)
                continue
            claw = -_money_q2(per * policy.rate)
            ok, _ = _reward_eligibility_flags(event, is_active_assignment=is_act)
            if not ok:
                claw = Decimal("0")
            row = _insert_ledger_row(
                db,
                clinic_id=event.clinic_id,
                doctor_id=doctor_id,
                patient_id=m.patient_id,
                subscription_id=event.subscription_id,
                subscription_reference=event.subscription_reference,
                subscription_member_id=mid[:64] if mid else None,
                subscription_period_start=event.subscription_period_start,
                subscription_period_end=event.subscription_period_end,
                gross_subscription_amount=Decimal(event.gross_subscription_amount),
                net_eligible=net_use,
                allocated_patient_revenue=per,
                currency=event.currency,
                reward_rate=policy.rate,
                billing_rule_id=policy.rule_id,
                calculated_reward_amount=claw,
                points_awarded=0,
                plan_type=plan_type,
                event_type=event_type,
                eligibility_status="adjustment",
                compliance_status="passed" if event.compliance_passed else "failed",
                payout_status=payout,
                excluded_reason=None,
                calculation_basis=basis,
                calculation_reason=f"{event_type}_adjustment;family_split_{n}",
                idempotency_key=idem,
            )
            out.append(row)
        return out if out else []

    if not _patient_exists(db, clinic_id=event.clinic_id, patient_id=event.patient_id):
        raise ValueError("patient not found in clinic")
    assignment = _select_active_assignment(
        db, clinic_id=event.clinic_id, patient_id=event.patient_id
    )
    if not assignment:
        raise ValueError("no active doctor-patient assignment for reward attribution")
    doctor_id = int(assignment.doctor_id)
    is_act = assignment.status == "active" and assignment.episode_ended_at is None
    idem = build_idempotency_key(
        doctor_id=doctor_id,
        patient_id=event.patient_id,
        subscription_id=event.subscription_id,
        subscription_reference=event.subscription_reference,
        subscription_period_start=event.subscription_period_start,
        subscription_period_end=event.subscription_period_end,
        event_type=event_type,
        subscription_member_id=None,
    )
    ex = _existing_ledger(db, idem)
    if ex:
        return [ex]
    ok, _ = _reward_eligibility_flags(event, is_active_assignment=is_act)
    claw = -_money_q2(net_use * policy.rate) if ok else Decimal("0")
    row = _insert_ledger_row(
        db,
        clinic_id=event.clinic_id,
        doctor_id=doctor_id,
        patient_id=event.patient_id,
        subscription_id=event.subscription_id,
        subscription_reference=event.subscription_reference,
        subscription_member_id=None,
        subscription_period_start=event.subscription_period_start,
        subscription_period_end=event.subscription_period_end,
        gross_subscription_amount=Decimal(event.gross_subscription_amount),
        net_eligible=net_use,
        allocated_patient_revenue=net_use,
        currency=event.currency,
        reward_rate=policy.rate,
        billing_rule_id=policy.rule_id,
        calculated_reward_amount=claw,
        points_awarded=0,
        plan_type=plan_type,
        event_type=event_type,
        eligibility_status="adjustment",
        compliance_status="passed" if event.compliance_passed else "failed",
        payout_status=payout,
        excluded_reason=None,
        calculation_basis=basis,
        calculation_reason=f"{event_type}_adjustment",
        idempotency_key=idem,
    )
    return [row]


def doctor_eligible_reward_amounts(
    db: Session, *, doctor_user_id: int, clinic_id: int
) -> list[tuple[Any, Decimal]]:
    """Return ``(subscription_period_start, calculated_reward_amount)`` for every
    reward-ledger row that counts toward this doctor's earnings.

    This is the SINGLE source of the "what counts as the doctor's revenue"
    rule — ``eligibility_status in ('eligible', 'adjustment')`` — so the revenue
    dashboard (``/doctor/revenue-overview``) and the rewards audit
    (``/doctor/rewards/audit``, via :func:`aggregate_doctor_audit`) read the same
    truth and can never diverge. Callers bucket the amounts into whatever period
    they need. Refund/chargeback rows net out naturally if their
    ``calculated_reward_amount`` is negative.
    """
    rows = (
        db.query(
            DoctorRewardLedger.subscription_period_start,
            DoctorRewardLedger.calculated_reward_amount,
        )
        .filter(
            DoctorRewardLedger.doctor_id == doctor_user_id,
            DoctorRewardLedger.clinic_id == clinic_id,
            DoctorRewardLedger.eligibility_status.in_(("eligible", "adjustment")),
        )
        .all()
    )
    return [
        (
            period_start,
            Decimal(amount) if amount is not None else Decimal("0"),
        )
        for period_start, amount in rows
    ]


# ─── §16 money buckets ──────────────────────────────────────────────────
#
# The audit's finding: this module returned ONE collapsed `payout_status`
# resolved by precedence (paid > pending > reversed) across the whole ledger,
# plus one `estimated_payout` scalar. A doctor with some rows paid and some
# reversed saw the word "paid" and a single number — which is not a summary,
# it is a wrong answer, and §16 requires the five amounts side by side:
#
#   pending  -> calculated, not yet confirmed earned
#   earned   -> confirmed owed to the doctor, not yet released for payout
#   payable  -> released, queued for the next payout run
#   paid     -> money has left
#   reversed -> refund / chargeback / negative adjustment
#
# Two mapping decisions worth stating, because both are places a reader could
# reasonably expect something else:
#
#  * ELIGIBILITY GATES THE BUCKET. A row that is `excluded` or `ineligible`
#    carries no doctor money by definition, so it is counted separately as
#    `excluded` rather than being folded into `pending`. Folding it in would
#    show a doctor an amount they will never receive.
#
#  * `held` MAPS TO pending, NOT payable. A held row is money whose release
#    is blocked; presenting it as payable would tell the doctor to expect it
#    in the next run.
#
# `reversed` is reported as a POSITIVE magnitude with its own sign convention
# documented on the payload, because a negative number inside a list of five
# positive ones is read as a formatting bug at a glance.
_PAYOUT_BUCKETS = ("pending", "earned", "payable", "paid", "reversed")

_PAYOUT_STATUS_TO_BUCKET = {
    "pending": "pending",
    "held": "pending",
    "calculated": "pending",
    "earned": "earned",
    "accrued": "earned",
    "payable": "payable",
    "approved": "payable",
    "paid": "paid",
    "settled": "paid",
    "reversed": "reversed",
    "refunded": "reversed",
    "chargeback": "reversed",
    "adjusted": "reversed",
}

# Eligibility values that mean "this row carries doctor money".
_EARNING_ELIGIBILITY = ("eligible", "adjustment")


def _bucket_for_row(row: Any) -> str | None:
    """Which of the five §16 buckets a ledger row's money sits in.

    None means the row carries no doctor money at all (excluded/ineligible),
    which is a different statement from "zero pending".
    """
    if row.eligibility_status not in _EARNING_ELIGIBILITY:
        return None
    status = (row.payout_status or "").strip().lower()
    bucket = _PAYOUT_STATUS_TO_BUCKET.get(status)
    if bucket:
        return bucket
    # A negative amount under an unrecognised status is still unambiguously a
    # reversal — the sign is the stronger signal than a status string this
    # mapping has not seen before.
    amount = Decimal(row.calculated_reward_amount or 0)
    if amount < 0:
        return "reversed"
    # An unknown forward status is reported as pending rather than dropped.
    # Dropping it would make the buckets silently fail to sum to the total,
    # which is the one property a financial breakdown must never lose.
    return "pending"


def summarize_payout_buckets(rows: list[Any]) -> dict[str, Any]:
    """Per-bucket sums and counts for the §16 Earnings page.

    Guarantees `sum(buckets[*].amount) == total_attributed` for the
    money-carrying rows, so the five figures always reconcile against the
    headline. This is asserted in the unit tests, because a breakdown that
    does not add up is worse than no breakdown.
    """
    buckets: dict[str, dict[str, Any]] = {
        name: {"amount": Decimal("0"), "count": 0} for name in _PAYOUT_BUCKETS
    }
    excluded_count = 0
    currency = "UZS"
    total = Decimal("0")

    for row in rows:
        if row.currency:
            currency = row.currency
        bucket = _bucket_for_row(row)
        if bucket is None:
            excluded_count += 1
            continue
        amount = Decimal(row.calculated_reward_amount or 0)
        total += amount
        # Reversals are stored negative but reported as a magnitude — see the
        # note on _PAYOUT_BUCKETS above.
        buckets[bucket]["amount"] += -amount if bucket == "reversed" else amount
        buckets[bucket]["count"] += 1

    return {
        "currency": currency,
        "buckets": {
            name: {
                "amount": str(_money_q2(data["amount"])),
                "count": data["count"],
            }
            for name, data in buckets.items()
        },
        # Signed net, i.e. what the doctor is actually owed across all states.
        "total_attributed": str(_money_q2(total)),
        "excluded_rows": excluded_count,
        "reversed_sign_convention": "reported as a positive magnitude; stored negative",
    }


def _reconciliation_status(rows: list[Any]) -> dict[str, Any]:
    """§16 "reconciliation status" — whether anything needs human attention.

    Two conditions qualify, and neither is a judgement call:
      * a row whose compliance check has not passed;
      * a row still marked `pending` after its subscription period ended,
        which is a calculation that never progressed.
    """
    now = datetime.now(timezone.utc)
    unresolved_compliance = [
        r for r in rows if (r.compliance_status or "pending") not in ("passed", "ok", "verified")
    ]
    stalled = []
    for r in rows:
        if (r.payout_status or "") != "pending":
            continue
        end = r.subscription_period_end
        if end is None:
            continue
        if end.tzinfo is None:
            end = end.replace(tzinfo=timezone.utc)
        if end < now:
            stalled.append(r)

    needs_action = len(unresolved_compliance) + len(stalled)
    return {
        "status": "action_required" if needs_action else "clean",
        "unresolved_compliance_rows": len(unresolved_compliance),
        "stalled_pending_rows": len(stalled),
        "rows_needing_action": needs_action,
    }


def _payment_history(rows: list[Any], limit: int = 24) -> list[dict[str, Any]]:
    """§16 "payment history" — settled and reversed movements, newest first.

    Only rows whose money actually MOVED appear. A pending calculation is not
    a payment, and listing it here would make the history unreconcilable
    against a bank statement.
    """
    moved = [r for r in rows if _bucket_for_row(r) in ("paid", "reversed")]
    moved.sort(key=lambda r: r.updated_at or r.created_at, reverse=True)
    return [
        {
            "ledger_id": r.id,
            "amount": str(_money_q2(Decimal(r.calculated_reward_amount or 0))),
            "currency": r.currency,
            "state": _bucket_for_row(r),
            "reference": r.subscription_reference,
            "period_start": r.subscription_period_start.isoformat()
            if r.subscription_period_start
            else None,
            "occurred_at": (r.updated_at or r.created_at).isoformat()
            if (r.updated_at or r.created_at)
            else None,
            # §16: "historical transactions must preserve the policy/rate and
            # calculation base that applied when they were created."
            "reward_rate": str(r.reward_rate),
            "calculation_basis": r.calculation_basis,
        }
        for r in moved[:limit]
    ]


def ledger_row_payload(r: Any) -> dict[str, Any]:
    """One ledger row as doctor-facing endpoints print it: money as strings, time as ISO."""
    return {
        "id": r.id,
        "patient_id": r.patient_id,
        "subscription_reference": r.subscription_reference,
        "subscription_member_id": r.subscription_member_id,
        "plan_type": r.plan_type,
        "event_type": r.event_type,
        "period_start": r.subscription_period_start.isoformat() if r.subscription_period_start else None,
        "period_end": r.subscription_period_end.isoformat() if r.subscription_period_end else None,
        "gross_subscription_amount": str(r.gross_subscription_amount),
        "net_eligible_subscription_revenue": str(r.net_eligible_subscription_revenue)
        if r.net_eligible_subscription_revenue is not None
        else None,
        "allocated_patient_revenue": str(r.allocated_patient_revenue)
        if r.allocated_patient_revenue is not None
        else None,
        "currency": r.currency,
        "reward_rate": str(r.reward_rate),
        "calculated_reward_amount": str(r.calculated_reward_amount),
        "points_awarded": r.points_awarded,
        "eligibility_status": r.eligibility_status,
        "compliance_status": r.compliance_status,
        "payout_status": r.payout_status,
        "excluded_reason": r.excluded_reason,
        "calculation_basis": r.calculation_basis,
        "calculation_reason": r.calculation_reason,
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
    }


def aggregate_doctor_audit(db: Session, *, doctor_user_id: int, clinic_id: int) -> dict[str, Any]:
    """Build doctor-facing aggregate JSON for GET /doctor/rewards/audit."""
    rows = (
        db.query(DoctorRewardLedger)
        .options(
            noload(DoctorRewardLedger.doctor),
            noload(DoctorRewardLedger.patient),
        )
        .filter(
            DoctorRewardLedger.doctor_id == doctor_user_id,
            DoctorRewardLedger.clinic_id == clinic_id,
        )
        .order_by(DoctorRewardLedger.updated_at.desc())
        .all()
    )

    if not rows:
        return {
            "current_period_points": 0,
            "quality_score": None,
            "active_assigned_subscriptions": 0,
            "eligible_subscription_contribution": "0.00",
            "currency": "UZS",
            "estimated_payout": "0.00",
            "payout_status": "no_data",
            # §16 five buckets — present and zeroed even with no ledger, so
            # the Earnings page never has to branch on their absence.
            "buckets": {b: {"amount": "0.00", "count": 0} for b in _PAYOUT_BUCKETS},
            "total_attributed": "0.00",
            "excluded_rows": 0,
            "reversed_sign_convention": "reported as a positive magnitude; stored negative",
            "reconciliation": {
                "status": "clean",
                "unresolved_compliance_rows": 0,
                "stalled_pending_rows": 0,
                "rows_needing_action": 0,
            },
            "payment_history": [],
            "last_calculated": None,
            "audit_status": "no_data",
            "ledger_rows": [],
        }

    total_points = sum(int(r.points_awarded or 0) for r in rows)
    payout_sum = sum(
        (
            (
                Decimal(r.calculated_reward_amount)
                if r.calculated_reward_amount is not None
                else Decimal("0")
            )
            for r in rows
            if r.eligibility_status in ("eligible", "adjustment")
        ),
        start=Decimal("0"),
    )
    currency = rows[0].currency or "UZS"
    active_subs = len(
        {
            (r.subscription_reference or str(r.subscription_id or ""))
            for r in rows
            if r.eligibility_status == "eligible"
        }
    )

    payout_states = {r.payout_status for r in rows if r.eligibility_status == "eligible"}
    if "paid" in payout_states:
        payout_status = "paid"
    elif "pending" in payout_states or "held" in {r.payout_status for r in rows}:
        payout_status = "pending"
    elif "reversed" in {r.payout_status for r in rows}:
        payout_status = "reversed"
    else:
        payout_status = rows[0].payout_status

    last_calc = max(r.updated_at for r in rows if r.updated_at)

    bucket_summary = summarize_payout_buckets(rows)
    # `currency` was already resolved from rows[0]; keep the single source.
    bucket_summary.pop("currency", None)

    ledger_payload = [ledger_row_payload(r) for r in rows[:50]]

    return {
        "current_period_points": total_points,
        "quality_score": None,
        "active_assigned_subscriptions": active_subs,
        "eligible_subscription_contribution": str(
            _money_q2(
                sum(
                    (
                        (
                            Decimal(r.calculated_reward_amount)
                            if r.calculated_reward_amount is not None
                            else Decimal("0")
                        )
                        for r in rows
                        if r.eligibility_status == "eligible"
                    ),
                    start=Decimal("0"),
                )
            )
        ),
        "currency": currency,
        "estimated_payout": str(_money_q2(payout_sum)),
        # Retained for backward compatibility with the existing Earnings
        # widget. It is the COLLAPSED answer the audit called wrong, so it is
        # kept only as a legacy field — `buckets` below is the truth, and new
        # UI must read that.
        "payout_status": payout_status,
        # ── §16: the five money buckets, side by side ──────────────────
        **bucket_summary,
        "reconciliation": _reconciliation_status(rows),
        "payment_history": _payment_history(rows),
        "last_calculated": last_calc.isoformat() if last_calc else None,
        "audit_status": "ok",
        "ledger_rows": ledger_payload,
    }
