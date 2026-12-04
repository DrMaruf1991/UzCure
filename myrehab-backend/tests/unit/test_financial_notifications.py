"""§16 financial notifications — and, mostly, when NOT to send one.

The audit found zero financial event types and zero financial template
strings: the reward ledger transitioned in total silence. But §16 asks for
these notifications and, in the same breath, forbids the obvious way to build
them:

    "Do not notify for every internal ledger transition or create repetitive
     financial notification spam."

So the interesting tests here are the negative ones. A notification is
produced by a change of BUCKET, never by a write — `doctor_rewards_service`
rewrites rows for recalculation, compliance re-checks and re-attribution, and
almost none of that is something a doctor wants to hear about.
"""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.services.financial_notifications import (
    MATERIAL_REVERSAL_MINIMUM,
    notify_ledger_transition,
    notify_subscription_attributed,
)
from app.services.notification_router import ROUTING_RULES
from app.services.notification_surfaces import (
    ACTION_REQUIRED,
    DOCTOR_SURFACES,
    actionability_for_event,
    event_types_for_surface,
    surface_for_event,
)


def _row(amount="500000.00", payout_status="paid", eligibility_status="eligible", doctor_id=7):
    return SimpleNamespace(
        id=11,
        doctor_id=doctor_id,
        patient_id=3,
        calculated_reward_amount=Decimal(amount),
        payout_status=payout_status,
        eligibility_status=eligibility_status,
        currency="UZS",
        subscription_reference="sub-9",
        calculation_reason="refund issued",
        excluded_reason=None,
    )


@pytest.fixture
def spy(monkeypatch):
    """Capture what would have been emitted, without a router or a DB.

    Patches `notify` (the sync router entry) because every financial rule is
    tier 2/3 — a queue write with no provider call, so there is nothing to
    await and the ledger's sync webhook can emit inside its own transaction.
    """
    sent = MagicMock()
    import app.services.notification_router as nr

    monkeypatch.setattr(nr, "notify", sent)
    return sent


class TestSilenceIsTheDefault:
    def test_same_bucket_is_not_a_notification(self, spy):
        """A recalculation that leaves the money where it was says nothing."""
        result = notify_ledger_transition(
            MagicMock(), _row(payout_status="paid"), previous_bucket="paid"
        )
        assert result is None
        spy.assert_not_called()

    def test_ineligible_row_never_notifies(self, spy):
        result = notify_ledger_transition(
            MagicMock(), _row(eligibility_status="excluded"), previous_bucket=None
        )
        assert result is None
        spy.assert_not_called()

    def test_row_without_a_doctor_never_notifies(self, spy):
        result = notify_ledger_transition(MagicMock(), _row(doctor_id=None), previous_bucket=None)
        assert result is None

    def test_landing_back_in_pending_is_not_news(self, spy):
        """Moving BACK to pending is a real state change and still not worth
        a push — there is nothing for the doctor to do about it."""
        result = notify_ledger_transition(
            MagicMock(), _row(payout_status="pending"), previous_bucket="earned"
        )
        assert result is None

    def test_immaterial_reversal_is_dropped(self, spy):
        """§16 asks about a "material" reversal. A rounding correction is not
        one, and paging a clinician about it is the low-value notification
        §18.12 exists to keep rare."""
        tiny = _row(amount=f"-{MATERIAL_REVERSAL_MINIMUM / 10}", payout_status="reversed")
        result = notify_ledger_transition(MagicMock(), tiny, previous_bucket="paid")
        assert result is None
        spy.assert_not_called()


class TestMeaningfulTransitionsDoNotify:
    @pytest.mark.parametrize(
        "status,previous,expected",
        [
            ("earned", "pending", "finance_share_earned"),
            ("payable", "earned", "finance_share_payable"),
            ("paid", "payable", "finance_payment_completed"),
        ],
    )
    def test_bucket_arrival_emits_its_event(self, spy, status, previous, expected):
        result = notify_ledger_transition(
            MagicMock(), _row(payout_status=status), previous_bucket=previous
        )
        assert result == expected
        spy.assert_called_once()

    def test_material_reversal_notifies(self, spy):
        big = _row(amount=f"-{MATERIAL_REVERSAL_MINIMUM * 10}", payout_status="reversed")
        result = notify_ledger_transition(MagicMock(), big, previous_bucket="paid")
        assert result == "finance_adjustment_reversal"

    def test_attribution_has_no_previous_bucket(self, spy):
        """A brand-new attribution is not a bucket move — there is nothing to
        compare it against, which is why it has its own entry point."""
        result = notify_subscription_attributed(MagicMock(), _row())
        assert result == "finance_subscription_attributed"

    def test_a_notification_failure_never_breaks_the_ledger(self, monkeypatch):
        """Money must be recordable even when the push path is broken."""
        import app.services.notification_router as nr

        monkeypatch.setattr(nr, "notify", MagicMock(side_effect=RuntimeError("down")))
        result = notify_ledger_transition(
            MagicMock(), _row(payout_status="paid"), previous_bucket="payable"
        )
        assert result is None  # reported, not raised


class TestFinancialCannotOutrankClinical:
    """§16 "clinical independence" / §22.14, enforced structurally."""

    _EVENTS = [e for e in ROUTING_RULES if e.startswith("finance_")]

    def test_financial_events_exist_now(self):
        """The audit's literal finding was zero of them."""
        assert len(self._EVENTS) >= 5

    def test_no_financial_event_is_tier_1(self):
        """Tier 1 bypasses quiet hours and the daily cap. Money never should."""
        for event in self._EVENTS:
            assert ROUTING_RULES[event]["tier"] in (2, 3), event

    def test_every_financial_event_lands_on_the_financial_surface(self):
        """§16: financial notifications stay visually separated from clinical
        alerts — enforceable only if the separation is decided server-side."""
        for event in self._EVENTS:
            assert surface_for_event(event) == "financial", event

    def test_no_clinical_event_leaked_onto_the_financial_surface(self):
        """The inverse guard, and the one the previous test cannot give."""
        assert event_types_for_surface("financial") == set(self._EVENTS)

    def test_only_reconciliation_demands_action(self):
        """Being told you earned something is not a task."""
        demanding = [e for e in self._EVENTS if actionability_for_event(e) == ACTION_REQUIRED]
        assert demanding == ["finance_reconciliation_required"]

    def test_every_financial_event_is_mutable(self):
        """§18.11 lists financial alerts as an optional doctor preference, and
        `mute_financial` exists so silencing them cannot also silence the
        clinical digests that share tier 3."""
        for event in self._EVENTS:
            assert ROUTING_RULES[event]["mute_key"] == "mute_financial", event

    def test_every_financial_event_is_deduped(self):
        """The anti-spam brake §16 asks for, in the routing table itself."""
        for event in self._EVENTS:
            assert ROUTING_RULES[event].get("dedup_minutes"), event

    def test_financial_is_still_a_declared_doctor_surface(self):
        assert "financial" in DOCTOR_SURFACES
