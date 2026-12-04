"""Commercial policy is data with a date, and history does not move.

v7 section 22. `doctor_rewards_service.REWARD_RATE = Decimal("0.33")` was a
module constant used at ten sites: policy living in Python, unchangeable without
a deployment, unschedulable, and unattributable.

The failures that matter once it becomes data:

  a policy change alters past payments  -> the single thing v7 names outright:
                                           "Commercial policy changes must not
                                           rewrite historical transactions"

  two rules cover one instant           -> the rate becomes whichever row the
                                           database returned first, so a
                                           payment amount is decided by query
                                           planning

  no rule, so fall back to a constant   -> money paid on an assumption, which
                                           is the thing being removed

  clinical code importing the engine    -> v7 requires clinical recommendation
                                           to stay technically separated from
                                           incentive calculation
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from tests.fixture_schema import create_tables, drop_tables

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_billing_rules.db")
os.environ.setdefault("ENVIRONMENT", "test")
# ENCRYPTION_KEY_V1, BLIND_INDEX_KEY_V1 and MYREHAB_SIGNING_KEY_V1 are set by
# tests/conftest.py, which pytest imports before any test module. Repeating
# the key material here duplicated secret-shaped strings across the tree for
# no behavioural gain -- and the secret scanner was right to object.

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.billing_rule import (
    BASIS_NET_ELIGIBLE_REVENUE,
    LEGACY_REWARD_RATE,
    RULE_DOCTOR_SUBSCRIPTION_REWARD,
    BillingRule,
)
from app.services import billing_rules as service

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine, expire_on_commit=False
)

TEST_TABLES = [BillingRule.__table__]

JAN = datetime(2026, 1, 1, tzinfo=timezone.utc)
JUL = datetime(2026, 7, 1, tzinfo=timezone.utc)
MAR = datetime(2026, 3, 1, tzinfo=timezone.utc)
AUG = datetime(2026, 8, 1, tzinfo=timezone.utc)


def setup_function():
    drop_tables(engine, TEST_TABLES)
    create_tables(engine, TEST_TABLES)


@pytest.fixture
def db():
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()


def _rule(db, *, rate="0.33", frm=JAN, to=None, clinic_id=None, **kw):
    return service.create_rule(
        db,
        rule_type=RULE_DOCTOR_SUBSCRIPTION_REWARD,
        calculation_basis=BASIS_NET_ELIGIBLE_REVENUE,
        rate=Decimal(rate),
        effective_from=frm,
        effective_to=to,
        clinic_id=clinic_id,
        **kw,
    )


def _resolve(db, at, clinic_id=None):
    return service.resolve(
        db, rule_type=RULE_DOCTOR_SUBSCRIPTION_REWARD, at=at, clinic_id=clinic_id
    )


# --------------------------------------------------------------------------
# History does not move
# --------------------------------------------------------------------------


def test_a_policy_change_does_not_alter_what_a_past_period_resolves(db):
    """The requirement v7 names outright.

    A payment for a March period must resolve the March rule forever, however
    many times the rate changes afterwards.
    """
    _rule(db, rate="0.33", frm=JAN)
    before = _resolve(db, MAR)
    assert Decimal(str(before.rate)) == Decimal("0.33")

    service.schedule_change(
        db,
        rule_type=RULE_DOCTOR_SUBSCRIPTION_REWARD,
        new_rate=Decimal("0.30"),
        effective_from=JUL,
    )

    after = _resolve(db, MAR)
    assert after.id == before.id
    assert Decimal(str(after.rate)) == Decimal("0.33")
    # ...while the new period gets the new rate.
    assert Decimal(str(_resolve(db, AUG).rate)) == Decimal("0.30")


def test_the_superseded_rule_keeps_its_own_rate_and_window(db):
    """Rules are never edited in place; that is what makes the above true."""
    original = _rule(db, rate="0.33", frm=JAN)
    service.schedule_change(
        db,
        rule_type=RULE_DOCTOR_SUBSCRIPTION_REWARD,
        new_rate=Decimal("0.30"),
        effective_from=JUL,
    )

    db.refresh(original)
    assert Decimal(str(original.rate)) == Decimal("0.33")
    # SQLite drops tzinfo on round-trip; compare the instants, not the objects.
    assert service._aware(original.effective_from) == JAN
    # Closed at the changeover, not deleted.
    assert service._aware(original.effective_to) == JUL


def test_a_scheduled_future_change_leaves_today_alone(db):
    """Scheduling is the normal case and must be a no-op until it arrives."""
    _rule(db, rate="0.33", frm=JAN)
    service.schedule_change(
        db,
        rule_type=RULE_DOCTOR_SUBSCRIPTION_REWARD,
        new_rate=Decimal("0.30"),
        effective_from=AUG,
    )
    assert Decimal(str(_resolve(db, JUL).rate)) == Decimal("0.33")


def test_the_changeover_instant_belongs_to_the_successor(db):
    """Windows are half-open, so there is no instant both rules cover."""
    _rule(db, rate="0.33", frm=JAN)
    service.schedule_change(
        db,
        rule_type=RULE_DOCTOR_SUBSCRIPTION_REWARD,
        new_rate=Decimal("0.30"),
        effective_from=JUL,
    )
    assert Decimal(str(_resolve(db, JUL).rate)) == Decimal("0.30")
    assert Decimal(str(_resolve(db, JUL - timedelta(microseconds=1)).rate)) == Decimal("0.33")


def test_a_change_cannot_start_before_the_rule_it_replaces(db):
    """That would leave the earlier period with no policy at all."""
    _rule(db, rate="0.33", frm=JUL)
    with pytest.raises(service.BillingRuleError):
        service.schedule_change(
            db,
            rule_type=RULE_DOCTOR_SUBSCRIPTION_REWARD,
            new_rate=Decimal("0.30"),
            effective_from=JAN,
        )


def test_the_audit_trail_records_what_replaced_what(db):
    original = _rule(db, rate="0.33", frm=JAN)
    service.schedule_change(
        db,
        rule_type=RULE_DOCTOR_SUBSCRIPTION_REWARD,
        new_rate=Decimal("0.30"),
        effective_from=JUL,
        created_by_user_id=7,
        note="board decision",
    )

    rows = service.history(db, rule_type=RULE_DOCTOR_SUBSCRIPTION_REWARD)
    assert [Decimal(r["rate"]) for r in rows] == [Decimal("0.33"), Decimal("0.30")]
    assert rows[1]["supersedes_id"] == original.id
    assert rows[1]["created_by_user_id"] == 7
    assert rows[1]["note"] == "board decision"


# --------------------------------------------------------------------------
# One instant, one answer
# --------------------------------------------------------------------------


def test_an_overlapping_window_is_refused(db):
    """Two rules for one instant makes the rate a query-plan artefact."""
    _rule(db, rate="0.33", frm=JAN, to=JUL)
    with pytest.raises(service.BillingRuleError) as exc:
        _rule(db, rate="0.30", frm=MAR)
    assert "overlap" in str(exc.value).lower()


def test_an_open_ended_rule_blocks_any_later_overlap(db):
    _rule(db, rate="0.33", frm=JAN, to=None)
    with pytest.raises(service.BillingRuleError):
        _rule(db, rate="0.30", frm=AUG)


def test_adjacent_windows_do_not_overlap(db):
    """Half-open windows are what make a clean changeover expressible."""
    _rule(db, rate="0.33", frm=JAN, to=JUL)
    later = _rule(db, rate="0.30", frm=JUL)
    assert later.id is not None


def test_a_clinic_rule_overrides_the_platform_default_for_that_clinic(db):
    """An override, not an overlap -- and ordered deterministically."""
    _rule(db, rate="0.33", frm=JAN)
    _rule(db, rate="0.40", frm=JAN, clinic_id=12)

    assert Decimal(str(_resolve(db, MAR, clinic_id=12).rate)) == Decimal("0.40")
    assert Decimal(str(_resolve(db, MAR, clinic_id=99).rate)) == Decimal("0.33")
    assert Decimal(str(_resolve(db, MAR).rate)) == Decimal("0.33")


def test_two_rules_for_the_same_clinic_still_cannot_overlap(db):
    _rule(db, rate="0.40", frm=JAN, clinic_id=12)
    with pytest.raises(service.BillingRuleError):
        _rule(db, rate="0.45", frm=MAR, clinic_id=12)


# --------------------------------------------------------------------------
# Silence is not a rate
# --------------------------------------------------------------------------


def test_no_policy_resolves_to_nothing_rather_than_a_default(db):
    """A fallback constant is the exact thing this table removes."""
    assert _resolve(db, MAR) is None
    rate, rule = service.resolve_reward_rate(db, at=MAR)
    assert rate is None and rule is None


def test_a_period_before_any_rule_has_no_policy(db):
    _rule(db, rate="0.33", frm=JUL)
    assert _resolve(db, MAR) is None


def test_a_closed_rule_does_not_apply_after_its_window(db):
    _rule(db, rate="0.33", frm=JAN, to=JUL)
    assert _resolve(db, AUG) is None


@pytest.mark.parametrize("bad_rate", ["-0.1", "1.5"])
def test_a_rate_outside_zero_to_one_is_refused(db, bad_rate):
    with pytest.raises(service.BillingRuleError):
        _rule(db, rate=bad_rate)


def test_a_rule_without_a_calculation_basis_is_refused(db):
    """A rate means nothing without saying what it applies to."""
    with pytest.raises(service.BillingRuleError):
        service.create_rule(
            db,
            rule_type=RULE_DOCTOR_SUBSCRIPTION_REWARD,
            calculation_basis="vibes",
            rate=Decimal("0.33"),
            effective_from=JAN,
        )


def test_a_window_that_ends_before_it_starts_is_refused(db):
    with pytest.raises(service.BillingRuleError):
        _rule(db, frm=JUL, to=JAN)


def test_the_rule_that_set_the_rate_comes_back_with_it(db):
    """A ledger row storing only the number cannot say under what policy."""
    created = _rule(db, rate="0.33", frm=JAN)
    rate, rule = service.resolve_reward_rate(db, at=MAR)
    assert rate == Decimal("0.33")
    assert rule.id == created.id


# --------------------------------------------------------------------------
# Separation from clinical logic
# --------------------------------------------------------------------------


def test_clinical_code_does_not_import_the_incentive_engine():
    """v7 22: clinical recommendation stays technically separated from incentive
    calculation.

    A ratchet, not a fix -- the separation holds today. It is easy to break by
    adding one import, and impossible to notice afterwards, which is exactly the
    kind of property worth freezing.
    """
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[2] / "app"
    clinical_roots = [
        root / "features" / "plan_generation",
        root / "services" / "treatment_burden.py",
        root / "services" / "teach_back.py",
        root / "services" / "device_lifecycle.py",
        root / "services" / "care_transition.py",
    ]
    forbidden = ("billing_rules", "doctor_rewards_service", "DoctorRewardLedger")

    offenders = []
    for target in clinical_roots:
        files = [target] if target.is_file() else list(target.rglob("*.py"))
        for f in files:
            text = f.read_text(encoding="utf-8", errors="ignore")
            for line in text.splitlines():
                stripped = line.strip()
                if not (stripped.startswith("import ") or stripped.startswith("from ")):
                    continue
                if any(name in stripped for name in forbidden):
                    offenders.append(f"{f.relative_to(root)}: {stripped}")

    assert not offenders, (
        "clinical code imported the incentive engine, which v7 22 forbids: " + "; ".join(offenders)
    )


def test_the_legacy_rate_constant_is_documentation_not_a_live_default(db):
    """LEGACY_REWARD_RATE records where the seeded rule came from.

    Nothing resolves through it. If it were still a live fallback, an empty
    rules table would silently pay 33% -- and this test would fail, because
    resolution returns None.
    """
    assert LEGACY_REWARD_RATE == Decimal("0.33")
    assert _resolve(db, MAR) is None


# --------------------------------------------------------------------------
# The rewards service actually resolves policy, rather than a constant
# --------------------------------------------------------------------------


def _plan_policy(db, event):
    """The rule's plan-type lists, via the single resolution the service uses.

    Kept as a helper so these tests exercise the same code path production
    does -- one resolution yielding rate, rule id and eligibility together.
    """
    from app.services import doctor_rewards_service as rewards

    policy = rewards.resolve_reward_policy(db, event)
    return policy.eligible_types, policy.excluded_types


def _event(period_start):
    """The minimum a rate lookup needs. Not a full reward calculation."""
    from app.services.doctor_rewards_service import SubscriptionRewardEvent

    return SubscriptionRewardEvent(
        clinic_id=1,
        patient_id=1,
        subscription_reference="sub-1",
        subscription_period_start=period_start,
        subscription_period_end=period_start + timedelta(days=30),
        gross_subscription_amount=Decimal("100.00"),
    )


def test_the_rewards_service_reads_the_rate_from_the_table(db):
    """The whole point of the refactor, asserted at the injection point.

    Ten call sites used a module constant. They now resolve through here, so if
    this returns the table's rate the constant is genuinely gone from the
    calculation path.
    """
    from app.services import doctor_rewards_service as rewards

    _rule(db, rate="0.33", frm=JAN)
    assert rewards.resolve_reward_policy(db, _event(MAR)).rate == Decimal("0.33")

    service.schedule_change(
        db,
        rule_type=RULE_DOCTOR_SUBSCRIPTION_REWARD,
        new_rate=Decimal("0.30"),
        effective_from=JUL,
    )
    # A March period keeps the old rate; an August period gets the new one.
    assert rewards.resolve_reward_policy(db, _event(MAR)).rate == Decimal("0.33")
    assert rewards.resolve_reward_policy(db, _event(AUG)).rate == Decimal("0.30")


def test_the_rewards_service_records_which_rule_paid(db):
    from app.services import doctor_rewards_service as rewards

    created = _rule(db, rate="0.33", frm=JAN)
    assert rewards.resolve_reward_policy(db, _event(MAR)).rule_id == created.id


def test_the_rewards_service_refuses_to_pay_without_a_policy(db):
    """Loud failure beats money calculated from an assumed rate."""
    from app.services import doctor_rewards_service as rewards

    with pytest.raises(rewards.NoBillingPolicyError):
        rewards.resolve_reward_policy(db, _event(MAR)).rate


def test_no_hardcoded_rate_constant_survives_in_the_rewards_service():
    """A ratchet against the constant creeping back.

    The refactor is only durable if reintroducing `REWARD_RATE = Decimal(...)`
    fails here rather than quietly becoming the source of truth again.
    """
    import pathlib
    import re

    src = (
        pathlib.Path(__file__).resolve().parents[2]
        / "app"
        / "services"
        / "doctor_rewards_service.py"
    ).read_text(encoding="utf-8")

    offenders = [
        line.strip()
        for line in src.splitlines()
        if re.match(r"^[A-Z_]*RATE[A-Z_]*\s*=\s*Decimal\(", line.strip())
    ]
    assert not offenders, f"a hardcoded rate constant is back: {offenders}"


# --------------------------------------------------------------------------
# Plan-type eligibility is policy, not code
# --------------------------------------------------------------------------
#
# The rate moved into the rules table first; eligibility stayed hardcoded, so
# changing WHO qualifies still needed a deployment. That is the same section 22
# failure the rate fixed, left half-done. These pin the completed behaviour.


def _rule_with_types(db, *, eligible, excluded, frm=JAN):
    return service.create_rule(
        db,
        rule_type=RULE_DOCTOR_SUBSCRIPTION_REWARD,
        calculation_basis=BASIS_NET_ELIGIBLE_REVENUE,
        rate=Decimal("0.33"),
        effective_from=frm,
        eligible_plan_types=list(eligible),
        excluded_plan_types=list(excluded),
    )


def test_eligibility_comes_from_the_rule_not_from_code(db):
    """Change the rule, change who qualifies -- with no deployment."""

    _rule_with_types(db, eligible=["individual"], excluded=["clinic_bulk"])
    eligible, excluded = _plan_policy(db, _event(MAR))

    assert eligible == frozenset({"individual"})
    assert excluded == frozenset({"clinic_bulk"})
    # The legacy constants no longer decide anything.
    assert "family_premium" not in eligible


def test_a_clinic_paid_plan_is_excluded_by_the_rule(db):
    """A clinic paying UzCure directly leaves no subscription revenue to share:
    the reward exists for patients a doctor brought to the platform."""

    _rule_with_types(
        db,
        eligible=["individual", "individual_premium", "family", "family_premium"],
        excluded=["clinic_bulk", "enterprise", "corporate", "employer_paid"],
    )
    _eligible, excluded = _plan_policy(db, _event(MAR))
    for clinic_paid in ("clinic_bulk", "enterprise", "corporate", "employer_paid"):
        assert clinic_paid in excluded


def test_a_past_period_keeps_the_eligibility_that_applied_then(db):
    """Same guarantee the rate has: policy changes do not rewrite history.

    The two rules must carry DIFFERENT plan-type lists. An earlier version of
    this test used schedule_change, which copies the incumbent's lists forward
    -- so resolving "today" instead of the payment period returned the same
    answer either way and the test proved nothing. Mutation testing caught it.
    """

    # Jan -> Jul: family plans qualify.
    _rule_with_types(db, eligible=["individual", "family"], excluded=["clinic_bulk"], frm=JAN)
    first = _resolve(db, MAR)
    first.effective_to = JUL
    db.flush()

    # From Jul: family plans no longer qualify.
    _rule_with_types(db, eligible=["individual"], excluded=["clinic_bulk"], frm=JUL)

    march_eligible, _ = _plan_policy(db, _event(MAR))
    august_eligible, _ = _plan_policy(db, _event(AUG))

    assert "family" in march_eligible, "a March payment keeps March's eligibility"
    assert "family" not in august_eligible, "an August payment uses the new policy"


def test_the_legacy_constants_are_documentation_not_the_live_source(db):
    """They name where the seed came from. If they were still deciding, a rule
    naming a narrower set would have no effect -- which the first test proves
    it does."""
    from app.services import doctor_rewards_service as rewards

    assert "family_premium" in rewards.LEGACY_ELIGIBLE_PLAN_TYPES
    _rule_with_types(db, eligible=["individual"], excluded=[])
    eligible, _ = _plan_policy(db, _event(MAR))
    assert eligible == frozenset({"individual"})


def test_the_shipped_policy_names_the_real_product_tiers():
    """Guard against the policy drifting from the product again.

    v1076 seeded the plan lists from code constants -- individual /
    individual_premium / family / family_premium -- while the live product
    serves free / starter / pro / family / enterprise. Only `family` overlapped.
    Unmatched tiers fell through the unknown-plan fallback and were paid by
    accident rather than by policy, and the same fallback would have paid a
    reward on an unlisted CLINIC-paid tier.

    Read from the migration source so the assertion is about what actually
    ships, not about a constant restated in the test.
    """
    import pathlib

    src = (
        pathlib.Path(__file__).resolve().parents[2]
        / "alembic"
        / "versions"
        / "v1079_real_subscription_tiers.py"
    ).read_text(encoding="utf-8")

    eligible = src[src.index("_ELIGIBLE = ") : src.index("# Paid by a clinic")]
    excluded = src[src.index("_EXCLUDED = ") : src.index("def upgrade()")]

    # Patient-paid tiers earn the doctor a share.
    for tier in ("starter", "pro", "family"):
        assert f'"{tier}"' in eligible, f"{tier} must earn the doctor a share"

    # Nobody paid, so there is nothing to take a share of.
    assert '"free"' in excluded, "the free tier must not earn a reward"

    # The clinic pays UzCure directly; there is no patient subscription revenue.
    for clinic_paid in ("enterprise", "clinic_bulk", "employer_paid", "corporate"):
        assert f'"{clinic_paid}"' in excluded, f"{clinic_paid} is clinic-paid"

    # A tier cannot be both.
    assert '"free"' not in eligible
    assert '"enterprise"' not in eligible
