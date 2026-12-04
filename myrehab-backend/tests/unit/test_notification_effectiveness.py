"""§18.12 effectiveness metrics — and the shape the spec asks them to take.

§18.12 lists twelve things to track and closes with a warning that is really
a design constraint:

    "Do not optimize for notification click-through rate. Optimize for safe
     action, comprehension, low burden, and timely care."

So these tests pin two different kinds of thing. The arithmetic ones check
that the numbers are right. The framing ones check that the payload keeps
burden as a COST to drive down rather than an engagement metric to raise —
which is the difference between this module and an analytics dashboard.
"""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.services.notification_effectiveness import (
    _elapsed_minutes,
    _median_or_none,
    _MIN_SAMPLES_FOR_TIMING,
    _pct,
    compute_effectiveness,
)


# Every age below is measured from the test's own instant, the `now_utc` fixture (tests/conftest.py),
# read once when the test starts and passed to the factories. A module-level datetime.now() was read
# when pytest imported this module, minutes to hours before the test ran in the complete suite.


def _notif(now, **kw):
    base = dict(
        created_at=now - timedelta(hours=5),
        sent_at=now - timedelta(hours=5),
        read_at=None,
        acknowledged_at=None,
        resolved_at=None,
        is_resolved=False,
        delivery_state="sent",
        priority="normal",
        escalated_at=None,
        escalation_level=0,
        escalation_deadline_at=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _db(rows, suppressed=0):
    db = MagicMock()
    db.query.return_value.filter.return_value.all.return_value = rows
    db.query.return_value.filter.return_value.scalar.return_value = suppressed
    return db


class TestArithmetic:
    def test_elapsed_rejects_inverted_intervals(self, now_utc):
        """A resolve stamped before its ack is corrupt data, not a negative
        duration to average into the median."""
        assert _elapsed_minutes(now_utc, now_utc - timedelta(minutes=5)) is None

    def test_elapsed_handles_naive_timestamps_as_utc(self, now_utc):
        start = (now_utc - timedelta(minutes=10)).replace(tzinfo=None)
        assert _elapsed_minutes(start, now_utc) == pytest.approx(10.0, abs=0.1)

    def test_median_needs_a_minimum_sample(self):
        """One late alert is a story, not a rate — reported as None so a
        dashboard says "not enough data" instead of showing a number a
        reviewer might act on."""
        assert _median_or_none([5.0] * (_MIN_SAMPLES_FOR_TIMING - 1)) is None
        assert _median_or_none([5.0] * _MIN_SAMPLES_FOR_TIMING) == 5.0

    def test_median_not_mean_so_one_outlier_cannot_move_it(self):
        """A doctor on leave acknowledging three days late must not change
        "how fast do we typically respond"."""
        assert _median_or_none([10.0, 12.0, 11.0, 4320.0]) == 11.5

    def test_pct_of_nothing_is_none_not_zero(self):
        """0% read of 0 delivered would read as a failure that never happened."""
        assert _pct(0, 0) is None
        assert _pct(1, 4) == 25.0


class TestBurdenFraming:
    def test_skipped_and_failed_are_counted_apart(self, now_utc):
        """The v1096 distinction, carried into the metrics. A deliberately
        suppressed push is good behaviour; a failed one is an outage. One
        number cannot mean both."""
        rows = [
            _notif(now_utc, delivery_state="skipped"),
            _notif(now_utc, delivery_state="failed"),
            _notif(now_utc, delivery_state="sent"),
        ]
        out = compute_effectiveness(_db(rows), user_id=1)
        assert out["volume"]["suppressed_by_policy"] == 1
        assert out["volume"]["failed"] == 1
        assert out["volume"]["delivered"] == 1

    def test_duplicates_suppressed_is_reported(self, now_utc):
        """The counter added in v1097 — the one number that proves burden was
        kept LOW, which sending volume alone can never show."""
        out = compute_effectiveness(_db([_notif(now_utc)], suppressed=42), user_id=1)
        assert out["volume"]["duplicates_suppressed"] == 42

    def test_low_value_counts_only_old_unread_delivered_rows(self, now_utc):
        """A notification read by nobody two days on is the low-value signal.
        A fresh unread one is just fresh."""
        rows = [
            _notif(now_utc, created_at=now_utc - timedelta(days=5)),  # old, unread -> low value
            _notif(now_utc, created_at=now_utc - timedelta(hours=1)),  # too new to judge
            _notif(now_utc, created_at=now_utc - timedelta(days=5), read_at=now_utc),  # read
        ]
        out = compute_effectiveness(_db(rows), user_id=1)
        assert out["burden"]["low_value_notifications"] == 1

    def test_payload_does_not_lead_with_click_through(self, now_utc):
        """§18.12 explicitly forbids optimising for it, so it must not be the
        headline metric the page is built around."""
        out = compute_effectiveness(_db([_notif(now_utc)]), user_id=1)
        assert "click_through" not in str(out)
        assert "optimisation_note" in out


class TestTimeliness:
    def test_time_to_clinical_action_is_ack_to_resolve(self, now_utc):
        """Measured from acknowledgement, not creation. From creation it would
        mostly re-measure how long the alert sat unopened — which the ack
        metric already reports — and would hide how long the work itself takes.
        """
        rows = [
            _notif(
                now_utc,
                sent_at=now_utc - timedelta(minutes=100),
                acknowledged_at=now_utc - timedelta(minutes=40),
                resolved_at=now_utc - timedelta(minutes=10),
                is_resolved=True,
            )
            for _ in range(_MIN_SAMPLES_FOR_TIMING)
        ]
        out = compute_effectiveness(_db(rows), user_id=1)
        assert out["timeliness"]["median_time_to_acknowledge_min"] == pytest.approx(60.0, abs=0.5)
        assert out["timeliness"]["median_time_to_clinical_action_min"] == pytest.approx(
            30.0, abs=0.5
        )


class TestEscalationSuccess:
    def test_within_deadline_is_measured_against_the_rows_own_deadline(self, now_utc):
        """Per-condition deadlines mean the metric cannot use a shared window."""
        rows = [
            _notif(
                now_utc,
                escalation_deadline_at=now_utc - timedelta(minutes=10),
                acknowledged_at=now_utc - timedelta(minutes=30),  # in time
            ),
            _notif(
                now_utc,
                escalation_deadline_at=now_utc - timedelta(minutes=10),
                acknowledged_at=now_utc,  # late
            ),
        ]
        out = compute_effectiveness(_db(rows), user_id=1)
        assert out["escalation"]["armed"] == 2
        assert out["escalation"]["acknowledged_within_deadline"] == 1
        assert out["escalation"]["within_deadline_pct"] == 50.0

    def test_exhausted_ladder_is_reported_separately_from_failure(self, now_utc):
        """A clinic where escalation finds nobody has a COVERAGE gap, not an
        alerting bug — conflating the two would send someone to debug the
        wrong system."""
        rows = [_notif(now_utc, escalated_at=now_utc, escalation_level=-1)]
        out = compute_effectiveness(_db(rows), user_id=1)
        assert out["escalation"]["no_recipient_found"] == 1
        assert out["escalation"]["escalated"] == 0

    def test_escalation_success_means_someone_acknowledged(self, now_utc):
        rows = [
            _notif(now_utc, escalated_at=now_utc, escalation_level=1, acknowledged_at=now_utc),
            _notif(now_utc, escalated_at=now_utc, escalation_level=1),
        ]
        out = compute_effectiveness(_db(rows), user_id=1)
        assert out["escalation"]["escalated"] == 2
        assert out["escalation"]["escalation_success"] == 1
        assert out["escalation"]["escalation_success_pct"] == 50.0
