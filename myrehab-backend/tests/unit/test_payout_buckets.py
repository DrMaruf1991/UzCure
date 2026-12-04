"""§16 earnings — five money buckets that reconcile.

The audit's finding: `aggregate_doctor_audit` returned ONE collapsed
`payout_status` resolved by precedence (paid > pending > reversed) across the
whole ledger, plus one `estimated_payout`. A doctor with some rows paid and
some reversed saw the word "paid" and a single number.

The property that makes the replacement trustworthy is not that it has five
fields — it is that the five ADD UP to the headline. A breakdown that does not
reconcile is worse than no breakdown, because it invites the reader to believe
whichever number suits them.
"""

from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.services.doctor_rewards_service import (
    _PAYOUT_BUCKETS,
    _bucket_for_row,
    summarize_payout_buckets,
)


def _row(
    amount="100.00",
    payout_status="pending",
    eligibility_status="eligible",
    currency="UZS",
):
    return SimpleNamespace(
        id=1,
        calculated_reward_amount=Decimal(amount),
        payout_status=payout_status,
        eligibility_status=eligibility_status,
        currency=currency,
        compliance_status="passed",
        subscription_period_end=None,
        subscription_period_start=None,
        subscription_reference="sub-1",
        reward_rate=Decimal("0.33"),
        calculation_basis="net",
        updated_at=None,
        created_at=None,
    )


class TestBucketMapping:
    @pytest.mark.parametrize(
        "status,expected",
        [
            ("pending", "pending"),
            ("earned", "earned"),
            ("payable", "payable"),
            ("paid", "paid"),
            ("reversed", "reversed"),
            ("refunded", "reversed"),
            ("chargeback", "reversed"),
        ],
    )
    def test_known_statuses_map_to_their_bucket(self, status, expected):
        assert _bucket_for_row(_row(payout_status=status)) == expected

    def test_held_is_pending_not_payable(self):
        """A held row's release is BLOCKED. Calling it payable would tell the
        doctor to expect it in the next payout run."""
        assert _bucket_for_row(_row(payout_status="held")) == "pending"

    @pytest.mark.parametrize("eligibility", ["excluded", "ineligible"])
    def test_ineligible_rows_carry_no_doctor_money(self, eligibility):
        """None, not "pending" — folding these in would show a doctor an
        amount they will never receive."""
        assert _bucket_for_row(_row(eligibility_status=eligibility)) is None

    def test_negative_amount_under_unknown_status_is_a_reversal(self):
        """The sign is a stronger signal than an unrecognised status string."""
        assert _bucket_for_row(_row(amount="-50.00", payout_status="weird_new_state")) == "reversed"

    def test_unknown_forward_status_is_kept_not_dropped(self):
        """Dropping it would break the one property the breakdown must hold."""
        assert _bucket_for_row(_row(payout_status="brand_new_state")) == "pending"


class TestReconciliation:
    def test_buckets_sum_to_the_total(self):
        """The load-bearing property: the five figures reconcile against the
        headline, so the page can never show a breakdown that disagrees with
        its own summary."""
        rows = [
            _row(amount="100.00", payout_status="pending"),
            _row(amount="200.00", payout_status="earned"),
            _row(amount="300.00", payout_status="payable"),
            _row(amount="400.00", payout_status="paid"),
            _row(amount="-50.00", payout_status="reversed"),
        ]
        summary = summarize_payout_buckets(rows)

        signed = Decimal(summary["buckets"]["pending"]["amount"])
        signed += Decimal(summary["buckets"]["earned"]["amount"])
        signed += Decimal(summary["buckets"]["payable"]["amount"])
        signed += Decimal(summary["buckets"]["paid"]["amount"])
        signed -= Decimal(summary["buckets"]["reversed"]["amount"])

        assert signed == Decimal(summary["total_attributed"]) == Decimal("950.00")

    def test_reversed_is_reported_as_a_positive_magnitude(self):
        """A lone negative among five positives reads as a formatting bug."""
        summary = summarize_payout_buckets([_row(amount="-50.00", payout_status="reversed")])
        assert summary["buckets"]["reversed"]["amount"] == "50.00"
        assert Decimal(summary["total_attributed"]) == Decimal("-50.00")
        assert "positive magnitude" in summary["reversed_sign_convention"]

    def test_mixed_paid_and_reversed_no_longer_collapses_to_one_word(self):
        """The exact scenario the audit named: a doctor with some rows paid
        and some reversed must see both, not the higher-precedence word."""
        rows = [
            _row(amount="400.00", payout_status="paid"),
            _row(amount="-100.00", payout_status="reversed"),
        ]
        summary = summarize_payout_buckets(rows)
        assert summary["buckets"]["paid"]["amount"] == "400.00"
        assert summary["buckets"]["reversed"]["amount"] == "100.00"
        assert summary["buckets"]["paid"]["count"] == 1
        assert summary["buckets"]["reversed"]["count"] == 1

    def test_excluded_rows_are_counted_separately(self):
        summary = summarize_payout_buckets(
            [_row(eligibility_status="excluded"), _row(amount="10.00")]
        )
        assert summary["excluded_rows"] == 1
        assert Decimal(summary["total_attributed"]) == Decimal("10.00")

    def test_all_five_buckets_always_present(self):
        """The Earnings page must never branch on a missing bucket."""
        summary = summarize_payout_buckets([])
        assert set(summary["buckets"]) == set(_PAYOUT_BUCKETS)
        assert all(b["amount"] == "0.00" and b["count"] == 0 for b in summary["buckets"].values())
