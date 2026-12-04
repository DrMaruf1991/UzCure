"""v1063: stop inventing patient pain thresholds.

Revision ID: v1063_remove_pain_threshold_defaults
Revises: v1062_doctor_specialty_authority

Existing values are preserved because their provenance cannot safely be
inferred. New plan exercises and task snapshots receive a threshold only when
the approved plan explicitly supplies one.
"""

from alembic import op

revision = "v1063_remove_pain_threshold_defaults"
down_revision = "v1062_doctor_specialty_authority"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("plan_exercises", "stop_if_pain_exceeds", server_default=None)
    op.alter_column("daily_tasks", "stop_if_pain_exceeds", server_default=None)


def downgrade() -> None:
    op.alter_column("plan_exercises", "stop_if_pain_exceeds", server_default="7")
    op.alter_column("daily_tasks", "stop_if_pain_exceeds", server_default="7")
