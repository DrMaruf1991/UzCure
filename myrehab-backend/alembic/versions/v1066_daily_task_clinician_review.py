"""v1066: add auditable clinician review state for task safety flags."""

import sqlalchemy as sa
from alembic import op

revision = "v1066_daily_task_clinician_review"
down_revision = "v1065_link_exercise_outcomes_to_prescriptions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "daily_tasks",
        sa.Column("clinician_reviewed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "daily_tasks",
        sa.Column("clinician_reviewed_by", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "fk_daily_tasks_clinician_reviewed_by",
        "daily_tasks",
        "users",
        ["clinician_reviewed_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_daily_tasks_clinician_reviewed_at",
        "daily_tasks",
        ["clinician_reviewed_at"],
    )
    op.create_index(
        "ix_daily_tasks_clinician_reviewed_by",
        "daily_tasks",
        ["clinician_reviewed_by"],
    )


def downgrade() -> None:
    op.drop_index("ix_daily_tasks_clinician_reviewed_by", table_name="daily_tasks")
    op.drop_index("ix_daily_tasks_clinician_reviewed_at", table_name="daily_tasks")
    op.drop_constraint(
        "fk_daily_tasks_clinician_reviewed_by",
        "daily_tasks",
        type_="foreignkey",
    )
    op.drop_column("daily_tasks", "clinician_reviewed_by")
    op.drop_column("daily_tasks", "clinician_reviewed_at")
