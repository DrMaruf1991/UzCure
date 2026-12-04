"""Write a delivery receipt in the same transaction as its notification."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.notification import NotificationDedupKey


def lock_delivery_key(db, *, user_id: int, event_type: str, ref_key: str) -> None:
    """Serialize admission until the notification and receipt commit together.

    Locking an existing receipt cannot protect its first insert. A transaction
    advisory lock covers that empty-key race without serializing other patients
    or recipients. Hash collisions only serialize two unrelated deliveries.
    """
    if not isinstance(db, Session) or db.get_bind().dialect.name != "postgresql":
        return
    identity = f"notification:{user_id}:{event_type}:{ref_key}".encode("utf-8")
    key = int.from_bytes(sha256(identity).digest()[:8], "big", signed=True)
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})


def record_delivery_receipt(
    db, *, user_id: int, event_type: str, ref_key: str, minutes: int
) -> None:
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=minutes)
    row = (
        db.query(NotificationDedupKey)
        .filter_by(
            user_id=user_id,
            event_type=event_type,
            ref_key=ref_key,
        )
        .first()
    )
    if row:
        row.expires_at = expires_at
    else:
        db.add(
            NotificationDedupKey(
                user_id=user_id, event_type=event_type, ref_key=ref_key, expires_at=expires_at
            )
        )
