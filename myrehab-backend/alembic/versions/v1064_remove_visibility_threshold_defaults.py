"""v1064: remove generic phase-eligibility threshold defaults.

Revision ID: v1064_remove_visibility_threshold_defaults
Revises: v1063_remove_pain_threshold_defaults

Existing values are preserved because their provenance cannot be inferred.
They remain non-executable until a separate structured, versioned, approved
progression policy exists. New rows receive no application-owned clinical rule.
"""

from alembic import op

revision = "v1064_remove_visibility_threshold_defaults"
down_revision = "v1063_remove_pain_threshold_defaults"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("plan_visibility_rules", "min_adherence_to_unlock", server_default=None)
    op.alter_column("plan_visibility_rules", "min_days_in_phase", server_default=None)


def downgrade() -> None:
    op.alter_column("plan_visibility_rules", "min_adherence_to_unlock", server_default="70")
    op.alter_column("plan_visibility_rules", "min_days_in_phase", server_default="7")
