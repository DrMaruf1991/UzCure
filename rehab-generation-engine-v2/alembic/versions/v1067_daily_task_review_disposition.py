"""v1067: record the clinician disposition that releases a task safety hold."""

import sqlalchemy as sa
from alembic import op

revision = "v1067_daily_task_review_disposition"
down_revision = "v1066_daily_task_clinician_review"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "daily_tasks",
        sa.Column("clinician_review_disposition", sa.String(length=40), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("daily_tasks", "clinician_review_disposition")
