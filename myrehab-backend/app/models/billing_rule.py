"""Effective-dated commercial policy — v7 section 22.

    "Implement an EFFECTIVE-DATED, configurable, auditable Provider Incentive &
     Billing Rules Engine ... without embedding a fixed percentage into clinical
     logic."

    "Commercial policy changes MUST NOT rewrite historical transactions."

WHAT WAS WRONG

`doctor_rewards_service.REWARD_RATE = Decimal("0.33")` — a module constant, used
at eight call sites. Commercial policy living in Python, which means:

    changing it needs a deployment;
    it cannot be scheduled to take effect on a date;
    nothing records who changed it, when, or why;
    and there is no way to express "33% until June, 30% after".

The ledger already stored `reward_rate` on each row, so historical payments were
not retroactively altered by editing the constant. That was the one part
already right, and it is preserved here: a rule is never edited in place either.

HOW A POLICY CHANGE WORKS

Rules are immutable rows with a validity window. Changing policy does not update
a rule; it closes the current one at the changeover instant and inserts a
successor starting there. Nothing that already happened moves, because a
transaction resolves the rule in force AT ITS OWN moment, not the rule in force
today.

    2024-01-01  ->  33%   [effective_to = 2026-07-01]
    2026-07-01  ->  30%   [effective_to = NULL, open-ended]

A payment for a subscription period starting in March 2026 resolves the first
row forever, whatever is added afterwards.

WHY OVERLAPS ARE A CONSTRAINT AND NOT A CONVENTION

Two rules covering the same instant for the same scope makes "what is the rate"
unanswerable, and an unanswerable rate becomes whichever row the database
happened to return first — a payment amount decided by query planning. The
service refuses to create an overlap; see billing_rules.create_rule.

SEPARATION FROM CLINICAL LOGIC

v7: "Clinical recommendation services must remain technically separated from
incentive calculation." Nothing in this module may be imported by clinical code,
and a guard test freezes that (tests/api/test_billing_rules.py).
"""

from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
)
from sqlalchemy.sql import func

from app.db.database import Base

# The doctor's share of eligible subscription revenue for patients they hold.
RULE_DOCTOR_SUBSCRIPTION_REWARD = "doctor_subscription_reward"

RULE_TYPES: frozenset[str] = frozenset({RULE_DOCTOR_SUBSCRIPTION_REWARD})

# What the rate is applied TO. Named explicitly because "33%" means nothing
# without it, and two deployments disagreeing about the basis would produce
# different money from identical rules.
BASIS_NET_ELIGIBLE_REVENUE = "net_eligible_subscription_revenue"
BASIS_GROSS_SUBSCRIPTION = "gross_subscription_amount"
BASIS_ALLOCATED_PATIENT_REVENUE = "allocated_patient_revenue"

CALCULATION_BASES: frozenset[str] = frozenset(
    {BASIS_NET_ELIGIBLE_REVENUE, BASIS_GROSS_SUBSCRIPTION, BASIS_ALLOCATED_PATIENT_REVENUE}
)

# The policy in force in code before this table existed, kept here as the
# documented origin of the seeded rule rather than as a live default. Nothing
# reads it at calculation time; see billing_rules.resolve.
LEGACY_REWARD_RATE = Decimal("0.33")


class BillingRule(Base):
    """One commercial policy, valid over one window, never edited.

    Immutability is the whole point. A rule that could be updated in place would
    silently change what a past transaction was calculated under, which is
    exactly what v7 forbids when it says policy changes must not rewrite
    historical transactions.
    """

    __tablename__ = "billing_rules"
    __table_args__ = (
        CheckConstraint("rate >= 0 AND rate <= 1", name="ck_billing_rule_rate_range"),
        CheckConstraint(
            "effective_to IS NULL OR effective_to > effective_from",
            name="ck_billing_rule_window",
        ),
        Index("ix_billing_rule_lookup", "rule_type", "clinic_id", "effective_from"),
    )

    id = Column(Integer, primary_key=True)
    rule_type = Column(String(60), nullable=False, index=True)

    # NULL means platform-wide. A clinic_id narrows the rule to one clinic, and
    # a clinic rule wins over the platform default for the same instant --
    # which is a deliberate specificity ordering, not an overlap.
    clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=True, index=True
    )

    calculation_basis = Column(String(60), nullable=False)
    rate = Column(Numeric(8, 6), nullable=False)
    currency = Column(String(8), nullable=False, default="UZS")

    # Which subscription products this rule pays on. Held as data because these
    # were also frozen in code (now LEGACY_ELIGIBLE_PLAN_TYPES / LEGACY_EXCLUDED_PLAN_TYPES), and
    # a new product should not require a deployment to become payable.
    eligible_plan_types = Column(JSON, nullable=False, default=list)
    excluded_plan_types = Column(JSON, nullable=False, default=list)

    # --- the window -------------------------------------------------------
    effective_from = Column(DateTime(timezone=True), nullable=False, index=True)
    # NULL is open-ended: in force until something supersedes it.
    effective_to = Column(DateTime(timezone=True), nullable=True, index=True)

    # --- audit ------------------------------------------------------------
    # v7 requires immutable financial audit. Who set this policy, when, and what
    # it replaced.
    created_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    supersedes_id = Column(
        Integer, ForeignKey("billing_rules.id", ondelete="RESTRICT"), nullable=True
    )
    note = Column(Text, nullable=True)
