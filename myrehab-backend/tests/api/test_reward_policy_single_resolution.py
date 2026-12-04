"""One payment must be calculated under ONE rule.

v7 section 22 makes commercial policy effective-dated data so that a payment can
be explained: this rate, from this rule, on this date. That guarantee holds only
if the rate and the rule id written on a ledger row come from the SAME
resolution.

They did not. `_rate()`, `_rule_id()` and `_plan_type_policy()` each issued their
own `resolve_reward_rate` query, and under READ COMMITTED every statement takes a
fresh snapshot. A rule change committing between two of those queries produced a
ledger row whose `reward_rate` came from the old rule and whose
`billing_rule_id` named the new one -- a row that cannot be audited, because the
number it stores was never the rate of the rule it cites.

This is not hypothetical: v1079 performs exactly that change (insert successor,
close predecessor), and `start.sh` runs migrations while the previous container
is still serving traffic.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from tests.fixture_schema import create_tables, drop_tables

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_reward_policy.db")
os.environ.setdefault("ENVIRONMENT", "test")

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.billing_rule import BillingRule
from app.models.clinic import Clinic
from app.models.patient import Patient
from app.services import doctor_rewards_service as svc

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine, expire_on_commit=False
)
TABLES = [BillingRule.__table__, Clinic.__table__, Patient.__table__]

PERIOD_START = datetime(2026, 3, 1, tzinfo=timezone.utc)


def setup_function():
    drop_tables(engine, TABLES)
    create_tables(engine, TABLES)


@pytest.fixture
def db():
    s = TestingSessionLocal()
    try:
        yield s
    finally:
        s.close()


def _event():
    return svc.SubscriptionRewardEvent(
        clinic_id=1,
        patient_id=2,
        subscription_reference="sub-race",
        subscription_period_start=PERIOD_START,
        subscription_period_end=PERIOD_START + timedelta(days=30),
        gross_subscription_amount=Decimal("100000"),
        plan_type="starter",
    )


def _rule(db, *, rate, eligible, effective_from, effective_to=None):
    r = BillingRule(
        rule_type="doctor_subscription_reward",
        clinic_id=None,
        calculation_basis="net_subscription_revenue",
        rate=rate,
        currency="UZS",
        eligible_plan_types=eligible,
        excluded_plan_types=["enterprise"],
        effective_from=effective_from,
        effective_to=effective_to,
        note="test",
    )
    db.add(r)
    db.flush()
    return r


def test_rate_rule_id_and_eligibility_come_from_one_resolution(db):
    """Resolve the policy, change the rule, resolve again -- all three answers
    must still describe the SAME rule.

    The interleaving is what a migration committing mid-calculation does.
    """
    old = _rule(
        db,
        rate=Decimal("0.33"),
        eligible=["individual"],
        effective_from=datetime(2020, 1, 1, tzinfo=timezone.utc),
    )
    event = _event()

    policy = svc.resolve_reward_policy(db, event)

    # A policy change lands between what used to be three separate queries.
    old.effective_to = datetime(2026, 2, 1, tzinfo=timezone.utc)
    new = _rule(
        db,
        rate=Decimal("0.50"),
        eligible=["starter", "pro"],
        effective_from=datetime(2026, 2, 1, tzinfo=timezone.utc),
    )
    db.flush()

    # Sanity: the change really is visible to a fresh resolution.
    assert svc.resolve_reward_policy(db, event).rule_id == new.id
    assert new.id != old.id

    # The already-resolved policy is internally consistent: the rate it carries
    # is the rate OF the rule it names, and the eligibility is that rule's.
    assert policy.rule_id == old.id
    assert policy.rate == Decimal("0.33")
    assert policy.eligible_types == frozenset({"individual"})


def test_one_event_resolves_the_policy_exactly_once(db):
    """The same decision resolved N times can be resolved N different ways.

    Counting queries is how this stays fixed: a future helper that resolves
    again reintroduces both the inconsistency and the per-member query storm.
    """
    _rule(
        db,
        rate=Decimal("0.33"),
        eligible=["starter"],
        effective_from=datetime(2020, 1, 1, tzinfo=timezone.utc),
    )
    event = _event()

    calls = {"n": 0}
    real = svc.billing_rules.resolve_reward_rate

    def counting(*a, **kw):
        calls["n"] += 1
        return real(*a, **kw)

    svc.billing_rules.resolve_reward_rate = counting
    try:
        policy = svc.resolve_reward_policy(db, event)
        # Everything a ledger row needs comes off the one resolution.
        _ = (policy.rate, policy.rule_id, policy.eligible_types, policy.excluded_types)
    finally:
        svc.billing_rules.resolve_reward_rate = real

    assert calls["n"] == 1, f"policy resolved {calls['n']} times for one event"


def test_no_policy_in_force_is_refused_not_defaulted(db):
    """A missing rule must still raise rather than pay from a constant."""
    with pytest.raises(svc.NoBillingPolicyError):
        svc.resolve_reward_policy(db, _event())


def test_the_service_has_exactly_one_policy_resolution_site():
    """One resolution point in the module -- structurally, not by convention.

    The query-count test above proves `resolve_reward_policy` itself resolves
    once. It cannot see a NEW helper that resolves again somewhere else, which
    is precisely how the defect arose: `_rate`, `_rule_id` and
    `_plan_type_policy` each grew their own query, and each looked reasonable
    alone.

    Single resolution is what makes internal consistency unconditional -- with
    one query there is no interval for a rule change to land in. So the
    invariant worth pinning is the count of resolution sites in the module, not
    the behaviour of any one caller.
    """
    import pathlib

    src = (
        pathlib.Path(__file__).resolve().parents[2]
        / "app"
        / "services"
        / "doctor_rewards_service.py"
    ).read_text(encoding="utf-8")

    sites = src.count("billing_rules.resolve_reward_rate(")
    assert sites == 1, (
        f"{sites} policy-resolution sites in doctor_rewards_service; "
        "expected exactly 1 (resolve_reward_policy). Every extra site is an "
        "interval in which a rule change can split rate from rule id."
    )


def test_a_missing_patient_still_fails_as_a_missing_patient(db):
    """Resolving the policy must not change WHICH failure a caller sees.

    The policy is resolved once per event, but resolving it too early reorders
    the failures: an event for a patient who is not in the clinic began raising
    NoBillingPolicyError instead of "patient not found in clinic". Both are
    errors, so every existing test still passed -- and an integration debugging
    a bad patient id would have been sent to look at billing configuration.

    Pinned because this regressed once while the fix above was being made.
    """
    db.add(Clinic(id=1, name="Test Clinic", slug="test-clinic", is_active=True))
    db.flush()  # clinic exists; patient deliberately does not

    with pytest.raises(ValueError, match="patient not found in clinic"):
        svc.process_subscription_reward_event(db, _event())
