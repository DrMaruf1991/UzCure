"""Recipient scope for trusted notification delivery, retaining tenant RLS.

Request identity governs inbox reads. Delivery may target another member of
that clinic (worker -> Doctor, Doctor -> Patient, or caregiver fan-out). Bind
that recipient only for the delivery operation, then restore the caller on
both the current transaction and later transactions. Never enable RLS bypass.
"""

from contextlib import contextmanager

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.rls_session import reset_current_user, set_current_user


@contextmanager
def recipient_delivery_scope(db: Session, recipient_id: int | None):
    if (
        recipient_id is None
        or not isinstance(db, Session)
        or db.get_bind().dialect.name != "postgresql"
    ):
        yield
        return

    # The caller may already have pending business writes. Flush them under
    # the caller's identity before entering the narrowly bounded delivery.
    db.flush()
    previous = db.execute(text("SELECT current_setting('app.user_id', true)")).scalar() or ""
    token = set_current_user(recipient_id)
    try:
        db.execute(
            text("SELECT set_config('app.user_id', :recipient, true)"),
            {"recipient": str(int(recipient_id))},
        )
        yield
        # Caregiver fan-out queues rows without committing. They must be
        # flushed before restoring the outer Doctor/Patient recipient.
        db.flush()
    finally:
        reset_current_user(token)
        # Failed transactions cannot accept SET; rollback clears SET LOCAL,
        # and the begin listener uses the restored context for the next one.
        if db.is_active and db.in_transaction():
            db.execute(
                text("SELECT set_config('app.user_id', :recipient, true)"), {"recipient": previous}
            )
