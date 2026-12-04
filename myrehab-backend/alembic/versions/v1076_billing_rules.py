"""v1076_billing_rules

Effective-dated commercial policy (v7 section 22).

WHY THIS SEEDS A ROW

`doctor_rewards_service.REWARD_RATE = Decimal("0.33")` is the policy in force
today. Moving it into a table without recording it would leave the platform with
no rule at all, and the resolver deliberately returns None rather than falling
back to a default -- so reward calculation would stop.

The seeded row therefore records what is ALREADY true. That is the opposite of
fabricating data: the rate, the basis and the plan-type lists are copied from the
constants they replace, and `effective_from` is set far enough back to cover
every subscription period the ledger already holds, so no historical row changes
what it would resolve.

After this, changing the rate is a data change with an effective date and an
author, not a deployment.

Also adds doctor_reward_ledger.billing_rule_id: a row that stores only the
number cannot answer "under what rule was this calculated" once more than one
has existed.

Revision ID: v1076_billing_rules
Revises: v1075_device_lifecycle
"""

import sqlalchemy as sa
from alembic import op

revision = "v1076_billing_rules"
down_revision = "v1075_device_lifecycle"
branch_labels = None
depends_on = None

# Copied verbatim from doctor_rewards_service, which this replaces as the
# source of truth. Changing either without the other would make the seeded rule
# disagree with the history it is meant to describe.
_LEGACY_RATE = "0.330000"
_LEGACY_BASIS = "net_eligible_subscription_revenue"
_LEGACY_ELIGIBLE = ["individual", "individual_premium", "family", "family_premium"]
_LEGACY_EXCLUDED = [
    "enterprise",
    "corporate",
    "clinic_bulk",
    "employer_paid",
    "insurance_contract",
]

# Before UzCure existed. Chosen so the seeded rule covers every subscription
# period already in the ledger -- a later start date would leave old periods
# resolving to no policy at all.
_EPOCH = "2000-01-01 00:00:00+00"


def upgrade() -> None:
    op.create_table(
        "billing_rules",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("rule_type", sa.String(length=60), nullable=False),
        sa.Column(
            "clinic_id",
            sa.Integer(),
            sa.ForeignKey("clinics.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("calculation_basis", sa.String(length=60), nullable=False),
        sa.Column("rate", sa.Numeric(8, 6), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False, server_default="UZS"),
        sa.Column("eligible_plan_types", sa.JSON(), nullable=False),
        sa.Column("excluded_plan_types", sa.JSON(), nullable=False),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("effective_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "supersedes_id",
            sa.Integer(),
            sa.ForeignKey("billing_rules.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("note", sa.Text(), nullable=True),
        sa.CheckConstraint("rate >= 0 AND rate <= 1", name="ck_billing_rule_rate_range"),
        sa.CheckConstraint(
            "effective_to IS NULL OR effective_to > effective_from",
            name="ck_billing_rule_window",
        ),
    )
    op.create_index("ix_billing_rules_rule_type", "billing_rules", ["rule_type"])
    op.create_index("ix_billing_rules_clinic_id", "billing_rules", ["clinic_id"])
    op.create_index("ix_billing_rules_effective_from", "billing_rules", ["effective_from"])
    op.create_index("ix_billing_rules_effective_to", "billing_rules", ["effective_to"])
    op.create_index(
        "ix_billing_rule_lookup", "billing_rules", ["rule_type", "clinic_id", "effective_from"]
    )

    billing_rules = sa.table(
        "billing_rules",
        sa.column("rule_type", sa.String),
        sa.column("clinic_id", sa.Integer),
        sa.column("calculation_basis", sa.String),
        sa.column("rate", sa.Numeric),
        sa.column("currency", sa.String),
        sa.column("eligible_plan_types", sa.JSON),
        sa.column("excluded_plan_types", sa.JSON),
        sa.column("effective_from", sa.DateTime),
        sa.column("effective_to", sa.DateTime),
        sa.column("note", sa.Text),
    )
    op.bulk_insert(
        billing_rules,
        [
            {
                "rule_type": "doctor_subscription_reward",
                # Platform-wide: this is the rule every clinic resolves against.
                "clinic_id": None,
                "calculation_basis": _LEGACY_BASIS,
                "rate": _LEGACY_RATE,
                "currency": "UZS",
                "eligible_plan_types": _LEGACY_ELIGIBLE,
                "excluded_plan_types": _LEGACY_EXCLUDED,
                "effective_from": _EPOCH,
                "effective_to": None,
                "note": (
                    "Seeded from doctor_rewards_service.REWARD_RATE, the policy already in "
                    "force in code before this table existed. Recording what was true, so "
                    "no existing ledger row resolves differently than it did."
                ),
            }
        ],
    )

    # Which policy produced this payment. Nullable because rows written before
    # this migration were calculated under the constant, and pointing them at
    # the seeded rule would assert a link that was never made -- their own
    # reward_rate column already records what they used.
    op.add_column(
        "doctor_reward_ledger", sa.Column("billing_rule_id", sa.Integer(), nullable=True)
    )
    op.create_foreign_key(
        "fk_doctor_reward_ledger_billing_rule",
        "doctor_reward_ledger",
        "billing_rules",
        ["billing_rule_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_doctor_reward_ledger_billing_rule_id", "doctor_reward_ledger", ["billing_rule_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_doctor_reward_ledger_billing_rule_id", table_name="doctor_reward_ledger")
    op.drop_constraint(
        "fk_doctor_reward_ledger_billing_rule", "doctor_reward_ledger", type_="foreignkey"
    )
    op.drop_column("doctor_reward_ledger", "billing_rule_id")
    op.drop_table("billing_rules")
