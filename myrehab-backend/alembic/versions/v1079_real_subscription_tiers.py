"""v1079_real_subscription_tiers

Name the actual subscription tiers in the billing policy.

v1076 seeded the reward rule's plan-type lists from the constants in
doctor_rewards_service: individual / individual_premium / family /
family_premium. Those describe the CODE. The product's plans, read from the live
landing-data endpoint, are free / starter / pro / family / enterprise -- of which
only `family` appeared in the seeded list at all.

WHY THAT MATTERED EVEN THOUGH PAYOUTS LOOKED RIGHT

A payment arriving as `starter` matched neither the eligible nor the excluded
list, so it fell through this branch in process_subscription_reward_event:

    if plan_type not in eligible_types and plan_type not in excluded_types:
        plan_type = "individual"
        basis = f"{basis};unknown_plan_treated_as_individual"

-- relabelled and paid at the full rate. The doctor was paid the right amount,
but because the tier was UNRECOGNISED, not because policy said it qualified.

The danger is the same branch in the other direction: a new CLINIC-paid tier
with an unfamiliar name would fall through it too and earn a reward it should
never earn, since the clinic pays UzCure directly and there is no patient
subscription revenue to share. Naming the real tiers turns an accident into a
decision.

WHY A SUCCESSOR RULE RATHER THAN AN EDIT

Rules are immutable -- that is what stops a policy change rewriting historical
transactions (v7 section 22). So the seeded rule is closed at the changeover
instant and a successor carries the corrected lists. Payments already made keep
resolving the rule in force when they were made.

The legacy names are retained alongside the real ones. If any integration still
emits `individual`, it must keep working; dropping a name is a separate,
deliberate decision.

Revision ID: v1079_real_subscription_tiers
Revises: v1078_backfill_organization_trust
"""

import sqlalchemy as sa
from alembic import op

revision = "v1079_real_subscription_tiers"
down_revision = "v1078_backfill_organization_trust"
branch_labels = None
depends_on = None

_RULE_TYPE = "doctor_subscription_reward"

# The product's patient-paid tiers, plus the legacy names kept for continuity.
# Lowercase because resolve_plan_type() normalises before comparing.
# Verified against the LIVE product, not against the code constants:
#   GET https://api.uzcure.com/api/public/landing-data -> subscription_plans
#   -> free, starter, pro, family, enterprise
#
# The patient-paid tiers are starter, pro and family. Legacy names are retained
# so any integration still emitting `individual` keeps working; dropping a name
# is a separate, deliberate decision.
_ELIGIBLE = '["starter", "pro", "family", "individual", "individual_premium", "family_premium"]'

# Paid by a clinic or an employer: the payer is not the patient, so there is no
# patient subscription revenue for a doctor to share in.
#
# `free` is excluded for a different reason -- nobody paid anything, so there is
# nothing to take a share OF. It matters because an unlisted plan falls through
# the unknown-plan fallback and is treated as eligible, which would mark a
# free-tier signup as an earning subscription.
_EXCLUDED = (
    '["free", "enterprise", "corporate", "clinic_bulk", "employer_paid", "insurance_contract"]'
)


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    elig = f"CAST('{_ELIGIBLE}' AS JSON)" if is_pg else f"'{_ELIGIBLE}'"
    excl = f"CAST('{_EXCLUDED}' AS JSON)" if is_pg else f"'{_EXCLUDED}'"

    # Close the rule currently in force, then insert its successor from the same
    # instant. Half-open windows mean the changeover moment belongs to exactly
    # one of them.
    op.execute(
        sa.text(
            f"""
            INSERT INTO billing_rules (
                rule_type, clinic_id, calculation_basis, rate, currency,
                eligible_plan_types, excluded_plan_types,
                effective_from, effective_to, supersedes_id, note
            )
            SELECT
                cur.rule_type, cur.clinic_id, cur.calculation_basis, cur.rate,
                cur.currency,
                {elig},
                {excl},
                CURRENT_TIMESTAMP,
                NULL,
                cur.id,
                'v1079: names the real patient-paid tiers (starter/pro/family) and excludes '
                'free. '
                'The v1076 seed carried the code constants, so real tiers fell through '
                'the unknown-plan fallback and were paid by accident rather than by policy.'
            FROM billing_rules cur
            WHERE cur.rule_type = '{_RULE_TYPE}'
              AND cur.clinic_id IS NULL
              AND cur.effective_to IS NULL
            """
        )
    )

    # Close the predecessor at the successor's start. Done second so the SELECT
    # above still sees it as the open rule.
    op.execute(
        sa.text(
            f"""
            UPDATE billing_rules
            SET effective_to = (
                SELECT s.effective_from FROM billing_rules s
                WHERE s.supersedes_id = billing_rules.id
                ORDER BY s.id DESC LIMIT 1
            )
            WHERE rule_type = '{_RULE_TYPE}'
              AND clinic_id IS NULL
              AND effective_to IS NULL
              AND EXISTS (
                  SELECT 1 FROM billing_rules s WHERE s.supersedes_id = billing_rules.id
              )
            """
        )
    )


def downgrade() -> None:
    # Reopen the predecessor, then drop the successor -- in that order, so the
    # policy is never left with no rule in force.
    op.execute(
        sa.text(
            f"""
            UPDATE billing_rules
            SET effective_to = NULL
            WHERE rule_type = '{_RULE_TYPE}'
              AND clinic_id IS NULL
              AND EXISTS (
                  SELECT 1 FROM billing_rules s
                  WHERE s.supersedes_id = billing_rules.id
                    AND s.note LIKE 'v1079:%'
              )
            """
        )
    )
    op.execute(sa.text("DELETE FROM billing_rules WHERE note LIKE 'v1079:%'"))
