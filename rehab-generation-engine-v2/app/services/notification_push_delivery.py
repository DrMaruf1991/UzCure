"""Deliver already-committed notifications: claim, send, record.

The Notification row is the outbox. Eligibility and bounded retry state are
durable; process death after the business commit leaves that row for the sweep.

Each push takes three steps, and only the middle one touches the network:

1. Claim. One short transaction, in a worker thread on its own session, locks
   the due row (FOR UPDATE SKIP LOCKED), counts the attempt, parks the row as
   a transient failure (`retrying`, or `failed` on the last attempt, with
   `outcome_unrecorded`), and commits.
2. Send. The provider call runs on the event loop with no session, so no
   pooled connection sits idle in a transaction across it.
3. Record. A second short transaction writes the provider's outcome and, for
   a dead token, clears it.

A claimed row is out of `due_push_filter` for RETRY_BACKOFF, so no other
dispatcher sends it while it may be in flight. That window is the httpx timeout
(10 s), plus the hourly on-loop FCM OAuth refresh, the executor queue for the
record hop and a pool checkout of up to 30 s: well under 5 min, and resends
stay capped at MAX_DELIVERY_ATTEMPTS either way. If the process dies between
claim and record, the row is what a transient failure leaves behind. The retry
sweeper sends it again after the backoff, and MAX_DELIVERY_ATTEMPTS bounds the
resends. Providers without idempotency can still leave an ambiguous receipt;
the payload carries the stable notification identity.
"""

from datetime import datetime, timedelta, timezone
from functools import partial
import logging

from sqlalchemy import and_, or_
from sqlalchemy.orm import sessionmaker

from app.core.db_thread import db_in_fresh_session
from app.db.rls_session import install_rls_session_listener
from app.models.notification import Notification, NotificationPreference
from app.services.notification_delivery_scope import recipient_delivery_scope
from app.services.notification_service import MAX_DELIVERY_ATTEMPTS, NotificationService

logger = logging.getLogger(__name__)
RETRY_BACKOFF = timedelta(minutes=5)
MAX_AGE = timedelta(hours=6)
# A claimed row carries this until its outcome is recorded, and keeps it if the
# process died in between.
OUTCOME_UNRECORDED = "outcome_unrecorded"


def due_push_filter(now):
    return and_(
        Notification.delivery_attempts < MAX_DELIVERY_ATTEMPTS,
        or_(
            and_(
                Notification.delivery_state == "queued",
                Notification.eligible_at.isnot(None),
                Notification.eligible_at <= now,
            ),
            and_(
                Notification.delivery_state == "retrying",
                Notification.last_attempt_at.isnot(None),
                Notification.last_attempt_at <= now - RETRY_BACKOFF,
            ),
        ),
    )


def _claim(db, *, notification_id, recipient_id):
    """Step 1. Returns `(attempt, target, title, body, data, preview)` for the
    send, or None when this push is not due, expired, gated or has no token.

    `preview` is the redacted (title, body) for the provider's lock-screen block;
    prepare_retry computes it while the template key is still in scope.
    """
    claim = None
    with recipient_delivery_scope(db, recipient_id):
        now = datetime.now(timezone.utc)
        notif = (
            db.query(Notification)
            .filter(
                Notification.id == notification_id,
                Notification.user_id == recipient_id,
                due_push_filter(now),
            )
            .with_for_update(skip_locked=True)
            .one_or_none()
        )
        if notif is None:
            return None
        created = notif.created_at
        if created and created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if created and created < now - MAX_AGE:
            notif.delivery_state = "failed"
            notif.delivery_error = "retry_window_expired"
        else:
            from app.services.notification_router import (
                ROUTING_RULES,
                UnifiedNotificationRouter,
            )

            router = UnifiedNotificationRouter(db)
            rules = ROUTING_RULES.get(notif.notification_type, ROUTING_RULES["general"])
            prefs = router._get_prefs(recipient_id)
            service = NotificationService(db)
            gated = (
                prefs
                and rules.get("target") == "patient"
                and not router._patient_push_allowed(prefs, notif.notification_type, rules)
            ) or router._daily_push_cap_exceeded(recipient_id, notif.priority, prefs)
            if gated:
                service._mark_skipped(notif, "prefs_quiet_or_cap_at_delivery")
            else:
                message = service.prepare_retry(notif)
                if message is not None:
                    notif.delivery_attempts = (notif.delivery_attempts or 0) + 1
                    notif.last_attempt_at = now
                    notif.delivery_state = (
                        "retrying" if notif.delivery_attempts < MAX_DELIVERY_ATTEMPTS else "failed"
                    )
                    notif.delivery_error = OUTCOME_UNRECORDED
                    claim = (notif.delivery_attempts, *message)
        db.commit()
    return claim


def _record(db, *, notification_id, recipient_id, attempt, token, outcome):
    """Step 3. Writes the outcome onto the row this dispatcher claimed."""
    with recipient_delivery_scope(db, recipient_id):
        notif = (
            db.query(Notification)
            .filter(
                Notification.id == notification_id,
                Notification.user_id == recipient_id,
                # Still this claim: a later claim would have counted another attempt.
                Notification.delivery_attempts == attempt,
            )
            # No I/O inside, so the lock is brief. A mark-read or a later claim
            # waits for this record rather than being overwritten by its flush.
            .with_for_update()
            .one_or_none()
        )
        if notif is not None:
            NotificationService(db)._record_outcome(notif, outcome)
        if outcome.token_dead:
            # Only the token the provider rejected; one registered since stays.
            db.query(NotificationPreference).filter(
                NotificationPreference.user_id == recipient_id,
                NotificationPreference.push_token == token,
            ).update({"push_token": None, "push_platform": None}, synchronize_session=False)
        db.commit()


async def deliver_prepared_pushes(bind, identities) -> dict:
    result = {"channels_succeeded": [], "errors": []}
    factory = sessionmaker(bind=bind, expire_on_commit=False)
    install_rls_session_listener(factory)
    for notification_id, recipient_id in identities:
        try:
            claim = await db_in_fresh_session(
                factory,
                partial(_claim, notification_id=notification_id, recipient_id=recipient_id),
            )
            if claim is None:
                continue
            attempt, target, title, body, data, preview = claim
            token = target.push_token  # _deliver blanks the snapshot's on a dead token
            outcome = await NotificationService(None)._deliver(
                target, title, body, data, preview
            )
            await db_in_fresh_session(
                factory,
                partial(
                    _record,
                    notification_id=notification_id,
                    recipient_id=recipient_id,
                    attempt=attempt,
                    token=token,
                    outcome=outcome,
                ),
            )
            if outcome.ok:
                result["channels_succeeded"].append(
                    "push" if outcome.channel == "fcm" else outcome.channel
                )
        except Exception as exc:
            # These sessions own delivery only. The caller's business commit
            # and durable notification remain intact for the next sweep.
            result["errors"].append(f"push_delivery:{notification_id}:{type(exc).__name__}")
            logger.exception("Prepared push failed notification_id=%s", notification_id)
    return result
