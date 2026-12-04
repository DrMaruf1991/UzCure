"""Money that has already been recorded is never rewritten — only answered.

The reward ledger's whole design rests on one rule, stated in billing_rule.py:
"Commercial policy changes MUST NOT rewrite historical transactions." A refund
is the case where that rule is easiest to break, because the obvious
implementation is to find the payment row and reduce it.

Nothing tested that. `process_subscription_reward_event` accepts three event
types — payment, refund, chargeback — and the entire refund/chargeback branch
(`_process_refund_or_chargeback`, ~90 lines) had no test drive it. The only two
mentions of "refund" anywhere in the suite were a status-to-bucket mapping in
test_payout_buckets, which is a pure function over a string and never reaches
the ledger.

These run the real path on real rows and pin the three distinctions the money
depends on:

  * a refund ADDS a negative adjustment; the original payment row is byte-for-
    byte what it was;
  * a refund is not a chargeback — one is reversed, the other is HELD, because
    a chargeback can still be contested and clawing it back early pays the
    doctor's money out of the clinic's pocket twice;
  * a renewal is a new period, not a repeat — the same doctor and patient
    across two periods earn twice, while the SAME period replayed by an
    at-least-once webhook earns once.

Requires Postgres: the ledger's NOT NULL foreign keys are unenforced on SQLite,
which is how an earlier version of these fixtures passed while pointing at rows
that did not exist.
"""
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
        reason="the ledger's foreign keys are only enforced on PostgreSQL",
    ),
]

from app.db.database import SessionLocal
from app.models.doctor_reward_ledger import DoctorRewardLedger
from app.services import billing_rules
from app.services.doctor_rewards_service import (
    SubscriptionRewardEvent,
    process_subscription_reward_event,
)

MARCH = datetime(2026, 3, 1, tzinfo=timezone.utc)
APRIL = datetime(2026, 4, 1, tzinfo=timezone.utc)
MAY = datetime(2026, 5, 1, tzinfo=timezone.utc)
RATE = Decimal("0.33")


@pytest.fixture
def clinic_with_one_attributed_patient():
    """A clinic, a doctor, their patient, and a commercial policy in force.

    All four are required: the service refuses to invent a rate (it raises
    NoBillingPolicyError rather than falling back to a constant), and a reward
    is attributed through the ACTIVE doctor-patient assignment, not the payload.
    """
    from app.models.clinic import Clinic
    from app.models.doctor_patient import DoctorPatient
    from app.models.patient import Patient
    from app.models.user import User

    db = SessionLocal()
    try:
        clinic = Clinic(name="Refund Ledger Clinic", slug="refund-ledger-clinic")
        db.add(clinic)
        db.flush()
        doctor = User(role="doctor")
        db.add(doctor)
        db.flush()
        patient = Patient(clinic_id=clinic.id)
        db.add(patient)
        db.flush()
        db.add(
            DoctorPatient(
                doctor_id=doctor.id,
                patient_id=patient.id,
                clinic_id=clinic.id,
                status="active",
            )
        )
        billing_rules.create_rule(
            db,
            rule_type="doctor_subscription_reward",
            calculation_basis="net_eligible_subscription_revenue",
            rate=RATE,
            effective_from=datetime(2024, 1, 1, tzinfo=timezone.utc),
            note="fixture policy",
        )
        db.commit()
        ids = {"clinic_id": clinic.id, "doctor_id": doctor.id, "patient_id": patient.id}
    finally:
        db.close()
    return ids


def _event(ids, *, period_start, event_type="payment", gross="100.00", **extra):
    return SubscriptionRewardEvent(
        clinic_id=ids["clinic_id"],
        patient_id=ids["patient_id"],
        subscription_reference="sub-ref-1",
        subscription_period_start=period_start,
        subscription_period_end=period_start + timedelta(days=30),
        gross_subscription_amount=Decimal(gross),
        plan_type="individual",
        event_type=event_type,
        **extra,
    )


def _process(event):
    """One event, committed, returned as detached plain values."""
    db = SessionLocal()
    try:
        rows = process_subscription_reward_event(db, event)
        db.commit()
        return [
            {
                "amount": r.calculated_reward_amount,
                "payout_status": r.payout_status,
                "eligibility_status": r.eligibility_status,
                "event_type": r.event_type,
                "basis": r.calculation_basis,
                "idempotency_key": r.idempotency_key,
                "period_start": r.subscription_period_start,
            }
            for r in rows
        ]
    finally:
        db.close()


def _ledger(ids):
    db = SessionLocal()
    try:
        return [
            {
                "amount": r.calculated_reward_amount,
                "payout_status": r.payout_status,
                "event_type": r.event_type,
                "period_start": r.subscription_period_start,
            }
            for r in db.query(DoctorRewardLedger)
            .filter(DoctorRewardLedger.clinic_id == ids["clinic_id"])
            .order_by(DoctorRewardLedger.id)
            .all()
        ]
    finally:
        db.close()


class TestARefundIsAnEntryNotAnEdit:
    def test_the_payment_row_is_untouched_and_a_negative_row_joins_it(
        self, clinic_with_one_attributed_patient
    ):
        """The rule the whole ledger rests on, executed.

        100.00 at 33% earns 33.00. A full refund adds −33.00; it does not
        reduce, void or restate the 33.00. Two rows, one history.
        """
        ids = clinic_with_one_attributed_patient
        paid = _process(_event(ids, period_start=MARCH))
        assert [r["amount"] for r in paid] == [Decimal("33.00")]

        refunded = _process(
            _event(ids, period_start=MARCH, event_type="refund", refund_amount=Decimal("100.00"))
        )
        assert [r["amount"] for r in refunded] == [Decimal("-33.00")]
        assert refunded[0]["payout_status"] == "reversed"
        assert refunded[0]["eligibility_status"] == "adjustment"
        assert refunded[0]["basis"].startswith("refund_amount")

        rows = _ledger(ids)
        assert len(rows) == 2, rows
        assert rows[0] == {
            "amount": Decimal("33.00"),
            "payout_status": "pending",
            "event_type": "payment",
            "period_start": MARCH,
        }, "the original payment must survive the refund exactly as it was"
        assert sum(r["amount"] for r in rows) == Decimal("0.00")

    def test_a_partial_refund_claws_back_only_its_own_share(
        self, clinic_with_one_attributed_patient
    ):
        """25 of 100 refunded is 8.25 clawed back, not 33.00 and not nothing.

        The clawback is computed from the REFUND amount at the period's rate —
        so a partial refund cannot over- or under-reverse by reading the
        payment row it is answering.
        """
        ids = clinic_with_one_attributed_patient
        _process(_event(ids, period_start=MARCH))
        refunded = _process(
            _event(ids, period_start=MARCH, event_type="refund", refund_amount=Decimal("25.00"))
        )
        assert refunded[0]["amount"] == Decimal("-8.25")
        assert sum(r["amount"] for r in _ledger(ids)) == Decimal("24.75")

    def test_a_replayed_refund_does_not_claw_twice(self, clinic_with_one_attributed_patient):
        """Payment webhooks are at-least-once; a redelivered refund is one refund.

        The idempotency key carries the event type, which is why the refund
        does not collide with the payment for the same period either — both
        rows exist, and neither can duplicate.
        """
        ids = clinic_with_one_attributed_patient
        _process(_event(ids, period_start=MARCH))
        refund = _event(
            ids, period_start=MARCH, event_type="refund", refund_amount=Decimal("100.00")
        )
        first = _process(refund)
        second = _process(refund)

        assert first[0]["idempotency_key"] == second[0]["idempotency_key"]
        assert len(_ledger(ids)) == 2, "the redelivery must not add a third row"
        assert sum(r["amount"] for r in _ledger(ids)) == Decimal("0.00")

    def test_a_chargeback_is_held_rather_than_reversed(self, clinic_with_one_attributed_patient):
        """The distinction that costs real money if it is collapsed.

        A refund is settled: the clinic chose to give the money back, so the
        doctor's share reverses. A chargeback is CONTESTED: the clinic may win
        it. Marking it reversed pays the reversal out before the dispute is
        decided, and a won dispute then has nothing to undo.
        """
        ids = clinic_with_one_attributed_patient
        _process(_event(ids, period_start=MARCH))
        disputed = _process(
            _event(
                ids,
                period_start=MARCH,
                event_type="chargeback",
                chargeback_amount=Decimal("100.00"),
            )
        )
        assert disputed[0]["payout_status"] == "held", "a contested charge is not a settled one"
        assert disputed[0]["amount"] == Decimal("-33.00")
        assert disputed[0]["basis"].startswith("chargeback_amount")


class TestARenewalIsANewPeriodNotARepeat:
    def test_two_periods_earn_twice_and_the_first_is_untouched(
        self, clinic_with_one_attributed_patient
    ):
        """A renewal is where "idempotent" and "recurring" have to coexist.

        The same doctor, patient and subscription reference across March and
        April must produce TWO rewards. The key that stops a redelivered
        webhook from double-paying is the same key that must not collapse a
        renewal into the payment before it.
        """
        ids = clinic_with_one_attributed_patient
        march = _process(_event(ids, period_start=MARCH))
        april = _process(_event(ids, period_start=APRIL))

        assert march[0]["idempotency_key"] != april[0]["idempotency_key"]
        rows = _ledger(ids)
        assert [r["period_start"] for r in rows] == [MARCH, APRIL]
        assert [r["amount"] for r in rows] == [Decimal("33.00"), Decimal("33.00")]

    def test_the_same_period_redelivered_earns_once(self, clinic_with_one_attributed_patient):
        """The other half of the same claim, or the first one proves nothing."""
        ids = clinic_with_one_attributed_patient
        event = _event(ids, period_start=MARCH)
        _process(event)
        _process(event)
        assert len(_ledger(ids)) == 1

    def test_each_period_pays_the_policy_in_force_when_it_ran(
        self, clinic_with_one_attributed_patient
    ):
        """Renewal is exactly where effective-dated policy earns its keep.

        BOTH rules are in place before either period is billed — 33% until
        1 May, 30% after — and the two periods are then processed in the same
        world. That ordering is the point: if the rate were resolved from the
        clock instead of from the period, March would pay today's 30% and this
        test would be red. Written the other way round first (change the policy
        BETWEEN the two payments) it passed even with the resolution hardcoded
        to a fixed instant, because each payment happened to be processed while
        its own rule was the latest one. A test that cannot fail is not
        evidence, so it was rebuilt this way.
        """
        ids = clinic_with_one_attributed_patient
        db = SessionLocal()
        try:
            # schedule_change is the supported way to move policy: it closes the
            # rule in force at the changeover and inserts its successor.
            # create_rule alone refuses, because the windows would overlap and
            # an overlapping rate is decided by whichever row came back first.
            billing_rules.schedule_change(
                db,
                rule_type="doctor_subscription_reward",
                new_rate=Decimal("0.30"),
                effective_from=MAY,
            )
            db.commit()
        finally:
            db.close()

        march = _process(_event(ids, period_start=MARCH))
        may = _process(_event(ids, period_start=MAY))

        assert march[0]["amount"] == Decimal("33.00"), "March pays March's policy"
        assert may[0]["amount"] == Decimal("30.00"), "May pays May's policy"
        assert [r["amount"] for r in _ledger(ids)] == [Decimal("33.00"), Decimal("30.00")]
