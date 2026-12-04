"""A tier-1 clinical alert must start its acknowledgement clock when raised.

`_dispatch_tier1` sets `escalation_deadline_at` on the async path, and the
escalation sweeper selects on

    Notification.escalation_deadline_at.isnot(None)
    AND Notification.escalation_deadline_at <= now          (notification_jobs.py:2072)

`route_sync` had no tier-1 branch at all: it wrote the notification row with
that field NULL and then handled only tiers 2, 3 and 4.

`patient_alert` is the platform's tier-1 clinical alert -- raised for a vitals
breach, deterioration, a critical lab, a check-in safety flag or a reported
concern -- and ALL SIX of its emitters call the SYNC `notify()`
(plan_monitoring, safety_monitor, checkin, patient_labs x2,
feedback_processing). plan_monitoring was retired on 2026-10-01 with home
monitoring; the other five remain.

So the sweeper could select ZERO rows. A critical alert was written and then sat
there forever: the raised -> acknowledged -> escalated loop could never close
for exactly the events that most need it, and a doctor who did not open the app
was never chased.

The clock is a database field, not a delivery channel. Push genuinely cannot
happen on a sync path; the deadline can, and must.

HOW THIS IS PROVEN. Earlier revisions of this file asserted on the SOURCE TEXT
of `route_sync` (`"escalation_deadline_at" in inspect.getsource(...)`). That
assertion passes on a codebase where the string occurs only in the comment that
explains the defect, or in dead code after a `return` -- which is exactly how
three other tests in this suite were fooled. Every test below now RUNS
`route_sync` against a real database and reads the PERSISTED row back, and the
sweeper invariant is proven by running the ACTUAL sweeper job and observing
which rows it acted on. Nothing here would survive the pre-fix behaviour.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.db.database import SessionLocal, engine
from app.models.notification import (
    Notification,
    NotificationDedupKey,
    NotificationDigestQueue,
    NotificationPreference,
)
from app.models.clinic import Clinic
from app.models.patient import Patient
from app.models.user import User
from app.services import notification_jobs
from app.services.escalation_policy import ack_deadline_for
from app.services.notification_router import (
    ROUTING_RULES,
    NotificationEvent,
    UnifiedNotificationRouter,
)
from tests.support import ensure_referenced_rows
from tests.fixture_schema import create_tables

# Ids chosen high and unique to this file so the shared SQLite test database is
# not disturbed by (or disturbing to) any other module.
_DOCTOR = 90410
_PATIENT = 90411
_CLINIC = 90412
_PATIENT_USER = 90413

_ARMED = "patient_alert"            # tier 1 WITH ack_timeout_minutes
_UNARMED_T1 = "mdt_meeting_starting"  # tier 1 WITHOUT one -- a deliberate decision
_TIER3 = "follow_up_reminder"       # routine digest item


_TABLES = [
    Notification.__table__,
    NotificationDedupKey.__table__,
    NotificationDigestQueue.__table__,
    NotificationPreference.__table__,
    Patient.__table__,
    Clinic.__table__,
    User.__table__,
]


def _wipe(s) -> None:
    s.query(Notification).filter(Notification.user_id == _DOCTOR).delete()
    s.query(NotificationDedupKey).filter(NotificationDedupKey.user_id == _DOCTOR).delete()
    s.query(NotificationDigestQueue).filter(
        NotificationDigestQueue.user_id == _DOCTOR
    ).delete()
    s.query(Patient).filter(Patient.id == _PATIENT).delete()
    s.commit()


@pytest.fixture
def db():
    create_tables(engine, _TABLES)
    s = SessionLocal()
    _wipe(s)
    # A real patient row: the sweeper looks one up to label the escalation, and
    # a missing table there would be swallowed by its per-row guard and read as
    # "the row was not selected".
    ensure_referenced_rows(s, clinic_id=_CLINIC, user_id=_PATIENT_USER)
    ensure_referenced_rows(s, user_id=_DOCTOR, role="doctor")
    s.add(
        Patient(
            id=_PATIENT,
            clinic_id=_CLINIC,
            user_id=_PATIENT_USER,
            enrollment_status="active",
        )
    )
    s.commit()
    try:
        yield s
    finally:
        _wipe(s)
        s.close()


def _route(db, event_type: str, **kw) -> dict:
    """Run the real sync router for one event and return its result dict."""
    router = UnifiedNotificationRouter(db)
    event = NotificationEvent(
        event_type=event_type,
        doctor_user_id=_DOCTOR,
        title="t",
        body="b",
        **kw,
    )
    return router.route_sync(event)


def _persisted(db, event_type: str) -> Notification:
    """Re-read the row FROM THE DATABASE, not from the identity map.

    `expire_all` forces a reload, so what is asserted on is what was actually
    written -- an in-memory attribute the flush never carried would not count.
    """
    db.expire_all()
    rows = (
        db.query(Notification)
        .filter(
            Notification.user_id == _DOCTOR,
            Notification.notification_type == event_type,
        )
        .all()
    )
    assert len(rows) == 1, f"expected exactly one {event_type} row, got {len(rows)}"
    return rows[0]


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


class _NoCloseSession:
    """The sweeper owns its session and closes it in `finally`.

    Handing it the test session directly would close the fixture's session
    mid-test, so this proxies everything except `close`.
    """

    def __init__(self, session):
        self._session = session

    def __getattr__(self, name):
        return getattr(self._session, name)

    def close(self):  # noqa: D401 - deliberately inert
        return None


def _run_sweeper_at(db, monkeypatch, moment: datetime) -> None:
    """Run the REAL escalation sweeper with the wall clock moved to `moment`.

    The router-written deadline is left exactly as persisted; only the clock
    advances, which is the real-world scenario the sweeper exists for.
    """

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):  # noqa: D401 - stdlib signature
            return moment if tz is not None else moment.replace(tzinfo=None)

    monkeypatch.setattr(notification_jobs, "datetime", _FrozenDatetime)
    monkeypatch.setattr(
        notification_jobs, "SessionLocal", lambda: _NoCloseSession(db)
    )
    asyncio.run(notification_jobs.critical_escalation_sweeper_job())
    db.expire_all()


# ── The premise ────────────────────────────────────────────────────────────


def test_patient_alert_is_still_a_tier_one_event():
    """Pin the premise: if this stops being tier 1, the fix must be revisited."""
    rules = ROUTING_RULES[_ARMED]
    assert rules.get("tier") == 1
    assert rules.get("ack_timeout_minutes"), "a tier-1 alert must declare a deadline"


def test_the_deadline_helper_returns_a_real_moment_for_this_event():
    """Guard against arming with None, which would leave the row unselectable."""
    assert ack_deadline_for(ROUTING_RULES[_ARMED]) is not None


def test_a_rule_with_no_timeout_stays_unarmed():
    """Rules without an ack timeout must not get an invented deadline."""
    assert ack_deadline_for({"tier": 1}) is None


# ── What route_sync actually persists ──────────────────────────────────────


def test_the_sync_path_persists_an_armed_deadline_on_the_row(db):
    """THE REGRESSION, executed. Run the real router; read the real row."""
    before = datetime.now(timezone.utc)
    result = _route(db, _ARMED, patient_id=_PATIENT)

    # The router never raises; it collects failures. A swallowed commit error
    # would otherwise leave this test green with nothing written.
    assert result["errors"] == [], result["errors"]
    assert "db_notification" in result["channels_succeeded"]

    row = _persisted(db, _ARMED)
    assert row.escalation_deadline_at is not None, (
        "the sync path wrote the row the sweeper looks for with a NULL "
        "deadline; the sweeper can never select it"
    )

    timeout = ROUTING_RULES[_ARMED]["ack_timeout_minutes"]
    deadline = _aware(row.escalation_deadline_at)
    assert before + timedelta(minutes=timeout) <= deadline <= datetime.now(
        timezone.utc
    ) + timedelta(minutes=timeout), (
        "the deadline must be THIS event's timeout from emission, not a global "
        "constant and not an arbitrary moment"
    )


def test_the_row_also_carries_its_dedup_identity(db):
    """The async path stores dedup_key; the sync row was anonymous, so nothing
    downstream could tell what identity it was admitted under."""
    _route(db, _ARMED, patient_id=_PATIENT)

    row = _persisted(db, _ARMED)
    assert row.dedup_key, "the persisted row carries no dedup identity"
    # The patient is part of the identity, so one patient's alert can never
    # suppress another's (see `_dedup_ref_key`). Proven on the stored value.
    assert f"patient:{_PATIENT}" in row.dedup_key


def test_a_tier_three_digest_item_is_not_armed(db):
    """A routine tier-3 item must not enter the escalation ladder."""
    result = _route(db, _TIER3)
    assert result["errors"] == [], result["errors"]

    row = _persisted(db, _TIER3)
    assert row.escalation_deadline_at is None, (
        "a routine digest item was armed for escalation; the sweeper would "
        "page a second clinician about a follow-up reminder"
    )


def test_a_tier_one_event_with_no_declared_timeout_stays_unarmed(db):
    """`mdt_meeting_starting` is tier 1 and deliberately carries no timeout.

    It takes the SAME inline-write branch as `patient_alert`, so this is the
    case that proves the arming is driven by the rule rather than applied to
    every row that passes through it. A doctor who does not tap a calendar
    reminder has not failed to act on a red flag.
    """
    result = _route(db, _UNARMED_T1, patient_id=_PATIENT)
    assert result["errors"] == [], result["errors"]

    row = _persisted(db, _UNARMED_T1)
    assert row.escalation_deadline_at is None
    assert row.dedup_key, "an unarmed tier-1 row still carries its identity"


# ── The invariant that actually matters ────────────────────────────────────


def test_the_escalation_sweeper_selects_the_armed_row_and_only_it(db, monkeypatch):
    """THE END-TO-END INVARIANT.

    Arming the field is only meaningful if the sweeper's OWN query -- not a
    copy of it written into this test -- matches the row. So the real job runs,
    with the clock moved past the deadline the router wrote, and the assertion
    is on the state change the sweeper makes: `escalated_at` is stamped on
    every row it acted on, and stays NULL on every row it never saw.

    No secondary clinician exists for this patient, so the ladder is exhausted
    (`escalation_level == -1`). That is still the sweeper ACTING on the row --
    an unselected row is untouched, which is precisely the pre-fix state.
    """
    _route(db, _ARMED, patient_id=_PATIENT)
    _route(db, _TIER3)
    _route(db, _UNARMED_T1, patient_id=_PATIENT)

    deadline = _aware(_persisted(db, _ARMED).escalation_deadline_at)
    assert deadline is not None, (
        "the sync router armed no deadline, so the sweeper has nothing to select"
    )
    _run_sweeper_at(db, monkeypatch, deadline + timedelta(minutes=1))

    assert _persisted(db, _ARMED).escalated_at is not None, (
        "the escalation sweeper's own query did not select the tier-1 alert "
        "the sync router had just written -- the closed loop never closes"
    )
    assert _persisted(db, _TIER3).escalated_at is None
    assert _persisted(db, _UNARMED_T1).escalated_at is None, (
        "an unarmed tier-1 row must be invisible to the sweeper by construction"
    )


def test_the_sweeper_does_not_fire_before_the_deadline(db, monkeypatch):
    """The clock is a deadline, not a trigger. One minute early is not late."""
    _route(db, _ARMED, patient_id=_PATIENT)

    deadline = _aware(_persisted(db, _ARMED).escalation_deadline_at)
    assert deadline is not None, "the sync router armed no deadline"
    _run_sweeper_at(db, monkeypatch, deadline - timedelta(minutes=1))

    assert _persisted(db, _ARMED).escalated_at is None, (
        "the doctor was still inside the acknowledgement window and a second "
        "clinician was paged anyway"
    )
