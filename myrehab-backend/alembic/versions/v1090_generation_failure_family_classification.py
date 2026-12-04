"""Backfill reason-qualified generation failures with their stable class.

Revision ID: v1090_generation_failure_family_classification
Revises: v1089_rls_close_unaccounted_tenant_tables

The safety interpreter emits a stable family plus a reason, for example
``SAFETY_INTERPRETATION_BLOCKED:immediate_clinical_review_required``.  The
episode classifier previously required an exact code and therefore stored NULL
for these reproducible clinical refusals.  Runtime classification now resolves
the family; this migration repairs rows written before that fix so episode
diagnosis remains truthful after deployment.
"""

from alembic import op
from sqlalchemy import text


revision = "v1090_generation_failure_family_classification"
down_revision = "v1089_rls_close_unaccounted_tenant_tables"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().execute(
        text(
            """
            UPDATE plan_generation_jobs
               SET failure_class = 'clinical'
             WHERE failure_class IS NULL
               AND (
                    upper(trim(error_code)) = 'SAFETY_INTERPRETATION_BLOCKED'
                    OR upper(trim(error_code)) LIKE 'SAFETY_INTERPRETATION_BLOCKED:%'
               )
            """
        )
    )


def downgrade() -> None:
    # Classification is audit data.  A downgrade cannot distinguish repaired
    # historical rows from rows correctly written by the fixed runtime, so it
    # must not erase a truthful clinical classification.
    pass
