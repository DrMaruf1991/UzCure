"""§16 doctor financial notifications — emitted on MEANINGFUL transitions only.

The audit's finding was blunt: `ROUTING_RULES` contained zero financial event
types and the template registry contained no financial strings, so the reward
ledger transitioned in total silence. A doctor learned that a subscription had
been attributed to them, or that a payment had landed, only by opening the
Earnings page and noticing a number had changed.

The hard part of this feature is NOT emitting. It is not emitting. §16 says,
in the same breath as it asks for these notifications:

    "Do not notify for every internal ledger transition or create repetitive
     financial notification spam."

So this module is built around a single rule: **a notification is produced by
a change of BUCKET, never by a write.** `doctor_rewards_service` rewrites
ledger rows for many reasons — recalculation, compliance re-checks, policy
re-attribution — and almost none of those change what the doctor would want
to be told. `notify_ledger_transition` takes the previous state explicitly
and returns None unless the money actually moved between the five §16 buckets.

Three further brakes, each closing a specific way this could become spam:

  * A no-op transition (same bucket) is dropped before any query runs.
  * Every event carries a `dedup_ref_key` of the ledger row, so the router's
    dedup window collapses repeated transitions on one subscription.
  * `finance_adjustment_reversal` fires only above a MATERIALITY floor. §16
    asks about a "material adjustment/reversal"; a rounding correction of a
    few soʻm is not one, and paging a clinician about it is exactly the
    low-value notification §18.12 asks us to keep rare.

Nothing here can interrupt clinical work: every rule is tier 2 or 3, so money
is structurally incapable of outranking a patient-care queue (§16 "clinical
independence", §22.14).

These emitters are SYNCHRONOUS, which follows from that tiering rather than
from convenience: a tier-2/3 event is enqueued to the coalesce or digest
queue and pushed later by its dispatcher cron, so emission is a pure database
write with no provider call to await. `route_sync` is therefore the complete
path, and it lets the ledger webhook — a sync endpoint — record money and
announce it inside the one transaction.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


# Bucket -> the event that announces ARRIVING in it. A transition into a
# bucket with no entry here is a real state change that is simply not worth a
# push (e.g. anything landing back in `pending`).
_ARRIVAL_EVENT = {
    "earned": "finance_share_earned",
    "payable": "finance_share_payable",
    "paid": "finance_payment_completed",
    "reversed": "finance_adjustment_reversal",
}

# Below this magnitude a reversal is not "material" in §16's sense. Expressed
# in the ledger's own currency unit; UZS is the only currency in production
# and 10 000 soʻm is well under a percent of a typical subscription share.
MATERIAL_REVERSAL_MINIMUM = Decimal("10000")


def _amount(row: Any) -> Decimal:
    try:
        return Decimal(row.calculated_reward_amount or 0)
    except Exception:
        return Decimal("0")


def _is_material_reversal(row: Any) -> bool:
    return abs(_amount(row)) >= MATERIAL_REVERSAL_MINIMUM


def notify_ledger_transition(
    db: Session,
    row: Any,
    *,
    previous_bucket: Optional[str],
) -> Optional[str]:
    """Emit at most one doctor notification for a ledger state change.

    Returns the event type emitted, or None when the transition was correctly
    judged not worth telling anyone about — which is the common case, and the
    reason this function returns a value at all: "we decided to stay quiet" is
    testable, whereas a bare `return` is not.
    """
    from app.services.doctor_rewards_service import _bucket_for_row
    from app.services.notification_router import notify

    if row is None or not getattr(row, "doctor_id", None):
        return None

    new_bucket = _bucket_for_row(row)
    if new_bucket is None or new_bucket == previous_bucket:
        # Either the row carries no doctor money, or nothing moved. Both are
        # silence, and both are correct.
        return None

    event = _ARRIVAL_EVENT.get(new_bucket)
    if not event:
        return None

    if event == "finance_adjustment_reversal" and not _is_material_reversal(row):
        logger.debug(
            "[Finance] immaterial reversal on ledger %s (%s) — not notifying",
            row.id,
            _amount(row),
        )
        return None

    amount = abs(_amount(row))
    params = {
        "amount": f"{amount:,.2f}",
        "currency": row.currency or "UZS",
        "reference": row.subscription_reference or f"ledger-{row.id}",
        "reason": row.calculation_reason or row.excluded_reason or "adjustment",
    }

    try:
        notify(
            db,
            event,
            doctor_user_id=row.doctor_id,
            patient_id=row.patient_id,
            template_key=event,
            template_params=params,
            severity="normal",
            reference_type="doctor_reward_ledger",
            reference_id=row.id,
            # Collapses repeated transitions on the SAME subscription inside
            # the routing rule's window, which is how a batch recalculation
            # producing several movements yields one notification.
            dedup_ref_key=f"ledger:{row.id}",
        )
    except Exception as exc:
        # A financial notification must never be able to break a ledger write.
        logger.error("[Finance] notify failed for ledger %s: %s", row.id, exc)
        return None

    return event


def notify_subscription_attributed(db: Session, row: Any) -> Optional[str]:
    """Announce a NEW eligible attribution — the one event with no prior state.

    Separate from `notify_ledger_transition` because attribution is not a
    bucket move: the row did not exist a moment ago, so there is no previous
    bucket to compare against and the transition logic would have nothing to
    say.
    """
    from app.services.doctor_rewards_service import _EARNING_ELIGIBILITY
    from app.services.notification_router import notify

    if row is None or not getattr(row, "doctor_id", None):
        return None
    if row.eligibility_status not in _EARNING_ELIGIBILITY:
        return None

    try:
        notify(
            db,
            "finance_subscription_attributed",
            doctor_user_id=row.doctor_id,
            patient_id=row.patient_id,
            template_key="finance_subscription_attributed",
            template_params={
                "amount": f"{abs(_amount(row)):,.2f}",
                "currency": row.currency or "UZS",
            },
            severity="normal",
            reference_type="doctor_reward_ledger",
            reference_id=row.id,
            dedup_ref_key=f"ledger:{row.id}",
        )
    except Exception as exc:
        logger.error("[Finance] attribution notify failed for ledger %s: %s", row.id, exc)
        return None
    return "finance_subscription_attributed"


def notify_reconciliation_required(
    db: Session, *, doctor_user_id: int, clinic_id: int, rows_needing_action: int
) -> Optional[str]:
    """Tell a doctor their ledger needs input before payout (§16).

    Driven by `_reconciliation_status`, so the notification and the Earnings
    page's reconciliation banner can never disagree about whether there is
    anything to do.
    """
    from app.services.notification_router import notify

    if rows_needing_action <= 0:
        return None
    try:
        notify(
            db,
            "finance_reconciliation_required",
            doctor_user_id=doctor_user_id,
            template_key="finance_reconciliation_required",
            template_params={"count": rows_needing_action},
            severity="high",
            reference_type="doctor_reward_period",
            reference_id=clinic_id,
            dedup_ref_key=f"reconciliation:{doctor_user_id}:{clinic_id}",
        )
    except Exception as exc:
        logger.error("[Finance] reconciliation notify failed for %s: %s", doctor_user_id, exc)
        return None
    return "finance_reconciliation_required"
