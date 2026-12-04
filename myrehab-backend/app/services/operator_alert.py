"""Operator alerts: a platform-integrity failure reaches the platform operators, durably.

F-08 (Fable red-team, b90074c): staging's audit hash chain was broken (audit_logs ids 1783-1786
and 1788-1791 deleted) and the twice-daily verifier only wrote
"AUDIT CHAIN INTEGRITY FAILURE broken_link=[1787, 1792]" to the container log; its run was
recorded as a success and nobody was told. A failure of the evidence the platform keeps about
itself is an operator matter, not a log line.

`alert_operators` stages one in-app notification for every active platform operator (users with
role "admin": the role the scheduler-runs and audit-chain admin endpoints require), deduplicated
per operator by `dedup_key` while an earlier copy is unresolved, so a defect that persists across
runs is not re-sent every run but stays open until someone resolves it. It never swallows a
failure: the caller decides what the run does next (the audit-chain job then fails its run, so
the scheduler run ledger records the failure as well).
"""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

OPERATOR_ROLE = "admin"
NOTIFICATION_TYPE = "operator_alert"


def alert_operators(db: Session, *, dedup_key: str, title: str, body: str) -> int:
    """Stage `title`/`body` for every active operator not already holding an unresolved copy.

    Returns the number of operators newly alerted. Commits its own rows. Raises when there is no
    active operator at all: an alert nobody can receive must not look delivered.
    """
    from app.models.notification import Notification
    from app.models.user import User

    operators = [
        uid for (uid,) in db.query(User.id)
        .filter(User.role == OPERATOR_ROLE, User.is_active.is_(True))
        .order_by(User.id)
        .all()
    ]
    logger.critical("[OPERATOR ALERT] %s: %s", title, body)
    if not operators:
        raise RuntimeError(f"operator alert has no recipient (no active '{OPERATOR_ROLE}' user): {title}")
    already = {
        uid for (uid,) in db.query(Notification.user_id)
        .filter(
            Notification.user_id.in_(operators),
            Notification.dedup_key == dedup_key,
            Notification.is_resolved.is_(False),
        )
        .all()
    }
    created = 0
    for uid in operators:
        if uid in already:
            continue
        db.add(
            Notification(
                user_id=uid,
                title=title[:200],
                body=body,
                notification_type=NOTIFICATION_TYPE,
                priority="critical",  # v976 CHECK: critical | high | normal
                category="operations",
                dedup_key=dedup_key[:160],
                delivery_channel="in_app",
            )
        )
        created += 1
    db.commit()
    return created
