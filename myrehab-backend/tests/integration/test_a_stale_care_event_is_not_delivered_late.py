"""A care event that sat too long is failed, not delivered late.

`notification_push_delivery._claim` carries a TTL — MAX_AGE, six hours — that
stops a queued push from firing long after the clinical moment it describes
has passed. A six-hour-old "patient deteriorating" alert arriving on a lock
screen is worse than no alert: it reads as current.

Nothing tested it. `retry_window_expired` appeared in no test in the suite, so
the age check could have been deleted and every green test would have stayed
green. These pin it, and pin that the TTL is distinguishable from the other
reasons a push does not go out — `skipped` (we chose not to) is not `failed`
(we could not), which is the §9 distinction the delivery state machine exists
to preserve.

Requires Postgres: `_claim` takes a row lock with `FOR UPDATE SKIP LOCKED`.
"""
import os
from datetime import datetime, timedelta, timezone

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
        reason="row-level claim locking requires real PostgreSQL",
    ),
]

from app.db.database import SessionLocal
from app.models.notification import Notification, NotificationPreference
from app.models.user import User
from app.services.notification_push_delivery import MAX_AGE, _claim

DOCTOR_ID = 9_310_001


def _seed(db, *, age, doctor_id=DOCTOR_ID):
    """One deliverable doctor alert, created `age` ago. Everything else equal."""
    now = datetime.now(timezone.utc)
    db.add(User(id=doctor_id, phone=f"+99895{doctor_id}", full_name="TTL Doctor", role="doctor"))
    db.flush()
    db.add(
        NotificationPreference(
            user_id=doctor_id, push_enabled=True, push_token="ttl-test-token", push_platform="fcm"
        )
    )
    notif = Notification(
        user_id=doctor_id,
        title="Patient deteriorating",
        body="Respiratory rate 28 and rising.",
        notification_type="patient_alert",
        priority="critical",
        delivery_state="queued",
        delivery_attempts=0,
        eligible_at=now - age,
        created_at=now - age,
    )
    db.add(notif)
    db.commit()
    return notif.id


def test_an_alert_older_than_the_ttl_is_failed_rather_than_pushed():
    with SessionLocal() as db:
        nid = _seed(db, age=MAX_AGE + timedelta(hours=1))
        claim = _claim(db, notification_id=nid, recipient_id=DOCTOR_ID)
        row = db.get(Notification, nid)

        assert claim is None, "a stale row must not be handed to the sender"
        assert row.delivery_state == "failed"
        assert row.delivery_error == "retry_window_expired"
        # It was never tried: this is a refusal to send, not an exhausted retry.
        assert row.delivery_attempts == 0
        assert row.sent_at is None


def test_the_same_alert_inside_the_ttl_is_attempted():
    """The contrast that makes the test above mean something: age is the only
    difference between this row and the stale one."""
    with SessionLocal() as db:
        nid = _seed(db, age=MAX_AGE - timedelta(hours=1))
        claim = _claim(db, notification_id=nid, recipient_id=DOCTOR_ID)
        row = db.get(Notification, nid)

        assert claim is not None, "a fresh, deliverable alert must reach the sender"
        assert row.delivery_attempts == 1
        assert row.delivery_error != "retry_window_expired"


def test_the_cutoff_sits_at_max_age_and_not_somewhere_earlier():
    """Bracket the boundary: thirty seconds under MAX_AGE lives, thirty seconds
    over dies. Pins WHERE the cutoff is, which the hour-wide cases above do not.

    Not tested at exactly MAX_AGE: `_claim` reads its own clock after the row is
    seeded, so the exact boundary is unreachable from a test without freezing
    time, and a test that races the clock is worse than no test.
    """
    with SessionLocal() as db:
        nid = _seed(db, age=MAX_AGE - timedelta(seconds=30))
        _claim(db, notification_id=nid, recipient_id=DOCTOR_ID)
        assert db.get(Notification, nid).delivery_error != "retry_window_expired"

    with SessionLocal() as db:
        nid = _seed(db, age=MAX_AGE + timedelta(seconds=30), doctor_id=DOCTOR_ID + 1)
        _claim(db, notification_id=nid, recipient_id=DOCTOR_ID + 1)
        assert db.get(Notification, nid).delivery_error == "retry_window_expired"


def test_no_push_token_is_skipped_not_expired():
    """`skipped` and `failed` must stay distinguishable: a recipient who turned
    push off is not an outage, and neither is a TTL."""
    with SessionLocal() as db:
        now = datetime.now(timezone.utc)
        db.add(User(id=DOCTOR_ID, phone="+998955931001", full_name="TTL Doctor", role="doctor"))
        db.flush()
        notif = Notification(
            user_id=DOCTOR_ID,
            title="Patient deteriorating",
            body="Respiratory rate 28 and rising.",
            notification_type="patient_alert",
            priority="critical",
            delivery_state="queued",
            delivery_attempts=0,
            eligible_at=now - timedelta(minutes=1),
            created_at=now - timedelta(minutes=1),
        )
        db.add(notif)
        db.commit()

        _claim(db, notification_id=notif.id, recipient_id=DOCTOR_ID)
        row = db.get(Notification, notif.id)

        assert row.delivery_state == "skipped"
        assert row.delivery_error != "retry_window_expired"
