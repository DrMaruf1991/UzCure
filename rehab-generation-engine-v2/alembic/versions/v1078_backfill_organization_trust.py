"""v1078_backfill_organization_trust

Make the cross-hospital trust gate enforceable without breaking live access.

v7 section 18 permits a doctor at Hospital B to read Hospital A's record "only
when BOTH ORGANIZATIONS ARE INTEGRATED into UzCure and the requesting clinician
has a valid care relationship and authorization/legal basis."

`get_cross_clinic_history` already enforced the second half -- an active,
revocable, attributable `cross_clinic_access` grant binding the viewing clinic
to the origin patient. It never checked the first half, because until v1077
there was nowhere to record that two organisations are integrated at all.

WHY THIS BACKFILLS RATHER THAN STARTING EMPTY

v1077 created `organization_trust` with no rows and nothing seeds it. Turning on
a trust check against an empty table would refuse EVERY cross-clinic read that
works today -- a fix that causes an outage, which is not a fix.

So this records what is already true. Every non-revoked `cross_clinic_access`
row is an existing, attributable authorisation that clinic A's record may be
read by clinic B. The distinct (origin, viewing) pairs of those grants ARE the
integrated organisation pairs; deriving them is preserving an established fact,
not inventing one. Same reasoning as seeding the billing rate from the constant
it replaced.

If no grants exist, this inserts nothing -- and enforcement then breaks nothing,
because nobody is reading across clinics.

SCOPES ARE WHAT THE ENDPOINT ACTUALLY DISCLOSES

Not the full catalogue. `get_cross_clinic_history` returns a diagnosis, rehab
plan counts and recent statuses, and progress/log/action counts. Granting more
than that would defeat the minimum-necessary rule this table exists to enforce.

Revision ID: v1078_backfill_organization_trust
Revises: v1077_exchange_governance
"""

import sqlalchemy as sa
from alembic import op

revision = "v1078_backfill_organization_trust"
down_revision = "v1077_exchange_governance"
branch_labels = None
depends_on = None

# Exactly what get_cross_clinic_history discloses today -- no wider.
_SCOPES = '["diagnoses", "rehab_plan", "outcomes"]'


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    scopes_expr = f"CAST('{_SCOPES}' AS JSON)" if is_pg else f"'{_SCOPES}'"

    # DISTINCT is applied to the two integer columns ONLY, inside a subquery.
    #
    # Selecting DISTINCT over the whole row fails on Postgres: the permitted
    # scopes are `json`, and `json` has no equality operator, so the planner
    # cannot deduplicate rows containing it ("could not identify an equality
    # operator for type json"). Narrowing DISTINCT to the pair is also what we
    # actually mean -- the relationship is between two organisations, and many
    # patient grants share one pair.
    #
    # The NOT EXISTS guard makes this idempotent: re-running must not create a
    # second relationship for a pair, which would make "is this pair trusted"
    # ambiguous in exactly the way the service refuses to resolve.
    op.execute(
        sa.text(
            f"""
            INSERT INTO organization_trust (
                disclosing_clinic_id, receiving_clinic_id, status,
                permitted_scopes, effective_from, note
            )
            SELECT
                pairs.origin_clinic_id,
                pairs.viewing_clinic_id,
                'active',
                {scopes_expr},
                CURRENT_TIMESTAMP,
                'Backfilled from existing active cross_clinic_access grants (v1078). '
                'Records an integration that was already in effect; scopes match what '
                'get_cross_clinic_history discloses.'
            FROM (
                SELECT DISTINCT origin_clinic_id, viewing_clinic_id
                FROM cross_clinic_access
                WHERE revoked_at IS NULL
                  AND origin_clinic_id IS NOT NULL
                  AND viewing_clinic_id IS NOT NULL
                  AND origin_clinic_id <> viewing_clinic_id
            ) AS pairs
            WHERE NOT EXISTS (
                SELECT 1 FROM organization_trust ot
                WHERE ot.disclosing_clinic_id = pairs.origin_clinic_id
                  AND ot.receiving_clinic_id = pairs.viewing_clinic_id
            )
            """
        )
    )


def downgrade() -> None:
    # Remove only what this migration inserted. A relationship an administrator
    # created deliberately must survive a downgrade.
    op.execute(
        sa.text(
            "DELETE FROM organization_trust "
            "WHERE note LIKE 'Backfilled from existing active cross_clinic_access grants (v1078).%'"
        )
    )
