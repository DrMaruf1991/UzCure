"""v1068: capture actual duration for duration-based rehabilitation tasks."""

import sqlalchemy as sa
from alembic import op

revision = "v1068_daily_task_actual_duration"
down_revision = "v1067_daily_task_review_disposition"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "daily_tasks",
        sa.Column("completed_duration_minutes", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("daily_tasks", "completed_duration_minutes")
