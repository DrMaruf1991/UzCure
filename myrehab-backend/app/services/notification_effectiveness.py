"""§18.12 notification effectiveness — measured, not assumed.

The audit's finding: §18.12 lists twelve things to track and NONE was
measured. The raw timestamps needed to derive time-to-acknowledgement were
already on the row, but nothing aggregated them, and suppressed duplicates
were dropped without a counter — so the claim "notification burden is
measured and low-value notifications can be identified" could not be
demonstrated at all.

The spec closes §18.12 with a warning that shapes this whole module:

    "Do not optimize for notification click-through rate. Optimize for safe
     action, comprehension, low burden, and timely care."

So this deliberately does NOT compute an open rate as a headline number. The
metrics here are ordered the way a safety review reads them:

  1. Did the critical ones get acknowledged, and how fast (timely care)?
  2. Did acknowledgement turn into a resolution (safe action)?
  3. How much did we send, and how much did we spare the user (low burden)?
  4. What fraction went unread — the LOW-VALUE signal, framed as a cost of
     over-notifying rather than as an engagement metric to raise.

Timings use the MEDIAN, not the mean. One alert acknowledged three days late
because a doctor was on leave should not be able to move the number that a
clinical-safety reviewer reads as "how fast do we typically respond".
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Any, Dict, List, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.notification import Notification, NotificationDedupKey

logger = logging.getLogger(__name__)


DEFAULT_WINDOW_DAYS = 30

# Below this many samples a median is a story about one or two events, not a
# rate. Reported as None so a dashboard shows "not enough data" rather than a
# number a reviewer might act on.
_MIN_SAMPLES_FOR_TIMING = 3

# A notification still unread this long after delivery is treated as
# low-value. Two days is deliberately generous: the point is to find events
# NOBODY ever cared about, not to punish a weekend.
_LOW_VALUE_AGE_HOURS = 48


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _elapsed_minutes(start: Optional[datetime], end: Optional[datetime]) -> Optional[float]:
    start, end = _aware(start), _aware(end)
    if start is None or end is None or end < start:
        return None
    return (end - start).total_seconds() / 60.0


def _median_or_none(samples: List[float]) -> Optional[float]:
    if len(samples) < _MIN_SAMPLES_FOR_TIMING:
        return None
    return round(median(samples), 1)


def _pct(part: int, whole: int) -> Optional[float]:
    if whole <= 0:
        return None
    return round((part / whole) * 100.0, 1)


def compute_effectiveness(
    db: Session,
    *,
    user_id: int,
    window_days: int = DEFAULT_WINDOW_DAYS,
) -> Dict[str, Any]:
    """The §18.12 metric set for one recipient over a rolling window."""
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=window_days)

    rows: List[Notification] = (
        db.query(Notification)
        .filter(Notification.user_id == user_id, Notification.created_at >= since)
        .all()
    )

    total = len(rows)

    # ── Delivery (§9 state machine, v1096) ─────────────────────────────
    # `skipped` is counted apart from `failed` on purpose. Conflating them is
    # the exact defect v1096 fixed: a deliberately suppressed push is good
    # behaviour, a failed one is an outage, and one number cannot mean both.
    delivered = sum(1 for r in rows if r.delivery_state in ("sent", "delivered"))
    failed = sum(1 for r in rows if r.delivery_state == "failed")
    suppressed_by_policy = sum(1 for r in rows if r.delivery_state == "skipped")

    read = sum(1 for r in rows if r.read_at is not None)
    acknowledged = sum(1 for r in rows if r.acknowledged_at is not None)
    resolved = sum(1 for r in rows if r.is_resolved)

    # ── Timings ────────────────────────────────────────────────────────
    ack_samples = [
        m
        for m in (_elapsed_minutes(r.sent_at or r.created_at, r.acknowledged_at) for r in rows)
        if m is not None
    ]
    # "Time to clinical action" is measured acknowledgement -> resolution.
    # From CREATION it would mostly measure how long the alert sat unopened,
    # which is already the ack metric — measuring it twice would hide the
    # thing this number exists to expose: how long the work itself takes.
    action_samples = [
        m
        for m in (_elapsed_minutes(r.acknowledged_at, r.resolved_at) for r in rows)
        if m is not None
    ]

    # ── Escalation success (§18.9) ─────────────────────────────────────
    # An escalation "succeeded" when the re-routed alert was subsequently
    # acknowledged by someone. `escalation_level < 0` marks the rows where the
    # ladder found nobody, which is counted separately — a clinic where that
    # number is non-zero has a coverage gap, not an alerting problem.
    escalated = [r for r in rows if r.escalated_at is not None and (r.escalation_level or 0) > 0]
    escalation_exhausted = sum(1 for r in rows if (r.escalation_level or 0) < 0)
    escalation_acknowledged = sum(1 for r in escalated if r.acknowledged_at is not None)

    armed = [r for r in rows if r.escalation_deadline_at is not None]
    met_deadline = sum(
        1
        for r in armed
        if r.acknowledged_at is not None
        and _aware(r.acknowledged_at) <= _aware(r.escalation_deadline_at)
    )

    # ── Burden (§18.6, §8) ─────────────────────────────────────────────
    # Duplicates suppressed is the counter added in v1097. It is reported next
    # to the send volume because the pair is the actual burden story: "we sent
    # N and spared you M" says something "we sent N" cannot.
    suppressed_dupes = (
        db.query(func.coalesce(func.sum(NotificationDedupKey.suppressed_count), 0))
        .filter(NotificationDedupKey.user_id == user_id)
        .scalar()
        or 0
    )

    low_value_cutoff = now - timedelta(hours=_LOW_VALUE_AGE_HOURS)
    low_value = sum(
        1
        for r in rows
        if r.read_at is None
        and r.delivery_state in ("sent", "delivered")
        and (_aware(r.created_at) or now) < low_value_cutoff
    )

    return {
        "window_days": window_days,
        "generated_at": now.isoformat(),
        "volume": {
            "total": total,
            "delivered": delivered,
            "failed": failed,
            "suppressed_by_policy": suppressed_by_policy,
            "duplicates_suppressed": int(suppressed_dupes),
            "per_day": round(total / window_days, 2) if window_days else None,
        },
        "engagement": {
            "read": read,
            "acknowledged": acknowledged,
            "resolved": resolved,
            "read_rate_pct": _pct(read, delivered),
            "acknowledgement_rate_pct": _pct(acknowledged, delivered),
        },
        "timeliness": {
            "median_time_to_acknowledge_min": _median_or_none(ack_samples),
            "median_time_to_clinical_action_min": _median_or_none(action_samples),
            "acknowledge_samples": len(ack_samples),
            "clinical_action_samples": len(action_samples),
        },
        "escalation": {
            "armed": len(armed),
            "acknowledged_within_deadline": met_deadline,
            "within_deadline_pct": _pct(met_deadline, len(armed)),
            "escalated": len(escalated),
            "escalation_success": escalation_acknowledged,
            "escalation_success_pct": _pct(escalation_acknowledged, len(escalated)),
            "no_recipient_found": escalation_exhausted,
        },
        "burden": {
            # The low-value RATE is the number to drive DOWN. It is named as a
            # cost, not as an inverse of engagement, so nobody is tempted to
            # improve it by sending more of what already gets opened.
            "low_value_notifications": low_value,
            "low_value_rate_pct": _pct(low_value, delivered),
            "dismissal_rate_pct": _pct(delivered - read, delivered),
        },
        "optimisation_note": (
            "Per §18.12 these are reported to optimise for safe action, "
            "comprehension, low burden and timely care — not click-through."
        ),
    }
