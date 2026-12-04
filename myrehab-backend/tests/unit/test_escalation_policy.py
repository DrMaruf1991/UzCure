"""§18.9 escalation — deadlines are per-condition, and the ladder is bounded.

The audit called this "the most clinically consequential gap": acknowledge and
resolve endpoints existed, but nothing watched for their absence, so a red
flag delivered to an off-duty doctor stayed unacknowledged forever.

Two properties carry the whole fix and are pinned here:

  1. The timeout is a property of the EVENT, never a global constant. §18.9
     says so by name, and a single universal window would either page a second
     clinician 15 minutes after a routine plan review or leave an emergency
     waiting two hours.
  2. Events that are tier-1 but not clinical escalations are UNARMED. Paging a
     second doctor because the first ignored a calendar reminder is alarm
     fatigue manufactured by the alerting system itself.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from app.services.escalation_policy import (
    MAX_ESCALATION_AGE_HOURS,
    ack_deadline_for,
    next_recipient,
)
from app.services.notification_router import ROUTING_RULES


_SENT = datetime(2026, 9, 1, 12, 0, tzinfo=timezone.utc)


class TestPerConditionDeadlines:
    def test_no_timeout_means_unarmed(self):
        """The absence of a timeout must not become a default one."""
        assert ack_deadline_for({}) is None
        assert ack_deadline_for({"tier": 1, "priority": "critical"}) is None

    def test_deadline_is_offset_from_send_time(self):
        deadline = ack_deadline_for({"ack_timeout_minutes": 15}, sent_at=_SENT)
        assert deadline == _SENT + timedelta(minutes=15)

    def test_naive_send_time_is_treated_as_utc(self):
        """Container clocks are UTC; a naive timestamp must not shift the
        deadline by the host's local offset."""
        naive = _SENT.replace(tzinfo=None)
        assert ack_deadline_for({"ack_timeout_minutes": 30}, sent_at=naive) == _SENT + timedelta(
            minutes=30
        )

    @pytest.mark.parametrize(
        "event,expected_minutes",
        [
            ("patient_emergency", 15),
            ("adverse_event_severe", 20),
            ("patient_alert", 30),
            ("plan_requires_review", 120),
        ],
    )
    def test_clinical_criticals_are_armed(self, event, expected_minutes):
        assert ROUTING_RULES[event]["ack_timeout_minutes"] == expected_minutes

    def test_timeouts_are_not_all_the_same(self):
        """§18.9: "Do not hardcode one universal acknowledgement timeout."

        This is the assertion that would fail if someone later "simplified"
        the table to a single shared constant.
        """
        windows = {
            rule["ack_timeout_minutes"]
            for rule in ROUTING_RULES.values()
            if rule.get("ack_timeout_minutes")
        }
        assert len(windows) > 1

    @pytest.mark.parametrize("event", ["mdt_meeting_starting", "teleconsult_reminder_doctor"])
    def test_scheduling_reminders_are_deliberately_unarmed(self, event):
        """Tier 1 because time-critical, but NOT a clinical escalation.

        A doctor who does not tap a meeting reminder has not failed to act on
        a red flag, and escalating it would be self-inflicted alarm fatigue.
        """
        assert ROUTING_RULES[event]["tier"] == 1
        assert "ack_timeout_minutes" not in ROUTING_RULES[event]

    def test_escalation_event_does_not_re_escalate(self):
        """A re-escalation of a re-escalation would loop a small clinic."""
        assert "ack_timeout_minutes" not in ROUTING_RULES["escalation_unacknowledged"]

    def test_horizon_is_bounded(self):
        """Past the horizon the sweeper stops, so a backlog cannot page
        clinicians about days-old events on first deploy."""
        assert 0 < MAX_ESCALATION_AGE_HOURS <= 48


class TestRecipientLadder:
    def test_no_patient_means_no_escalation(self):
        """A system-level critical has no care team to escalate into.

        Paging an arbitrary admin about a row they have no context for is
        worse than recording that the ladder found nobody.
        """
        assert next_recipient(MagicMock(), patient_id=None, current_user_id=7) is None

    def test_never_escalates_to_the_same_user(self, monkeypatch):
        """The original recipient is by definition not the second recipient."""
        import app.services.escalation_policy as ep

        monkeypatch.setattr(ep, "_peer_clinician", lambda db, **kw: 7)
        monkeypatch.setattr(ep, "_clinic_admin", lambda db, **kw: None)
        assert next_recipient(MagicMock(), patient_id=1, current_user_id=7) is None

    def test_peer_clinician_is_preferred_over_admin(self, monkeypatch):
        """A clinician can make the clinical decision; an admin can only
        relay it. The ladder must not skip the better rung."""
        import app.services.escalation_policy as ep

        monkeypatch.setattr(ep, "_peer_clinician", lambda db, **kw: 42)
        monkeypatch.setattr(ep, "_clinic_admin", lambda db, **kw: 99)
        assert next_recipient(MagicMock(), patient_id=1, current_user_id=7) == 42

    def test_falls_through_to_admin_when_no_peer(self, monkeypatch):
        import app.services.escalation_policy as ep

        monkeypatch.setattr(ep, "_peer_clinician", lambda db, **kw: None)
        monkeypatch.setattr(ep, "_clinic_admin", lambda db, **kw: 99)
        assert next_recipient(MagicMock(), patient_id=1, current_user_id=7) == 99

    def test_a_failing_rung_does_not_break_the_ladder(self, monkeypatch):
        """A lookup error must not cost the escalation its remaining options —
        the whole point of the sweeper is that silence has consequences."""
        import app.services.escalation_policy as ep

        def boom(db, **kw):
            raise RuntimeError("db down")

        monkeypatch.setattr(ep, "_peer_clinician", boom)
        monkeypatch.setattr(ep, "_clinic_admin", lambda db, **kw: 99)
        assert next_recipient(MagicMock(), patient_id=1, current_user_id=7) == 99

    def test_exhausted_ladder_returns_none_rather_than_guessing(self, monkeypatch):
        import app.services.escalation_policy as ep

        monkeypatch.setattr(ep, "_peer_clinician", lambda db, **kw: None)
        monkeypatch.setattr(ep, "_clinic_admin", lambda db, **kw: None)
        assert next_recipient(MagicMock(), patient_id=1, current_user_id=7) is None
