"""v1133: plan_generation_jobs.updated_at, the poll's change marker (program C3).

The poll's weak ETag covers (status, progress_step, updated_at, edit_count),
and the row had no change time. Additive and nullable, so the image before
this one keeps working against it; rollback is a forward image.

Revision ID: v1133_plan_job_updated_at
Revises: v1132_plan_generation_ledger_rls
"""

import sqlalchemy as sa
from alembic import op

revision = "v1133_plan_job_updated_at"
down_revision = "v1132_plan_generation_ledger_rls"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        # ADD COLUMN takes ACCESS EXCLUSIVE on a hot table. Queued behind one
        # long transaction it would stall every poll, list and submit queued
        # behind it; failing after 5 s is the cheaper outcome (as in v1132).
        op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        "plan_generation_jobs",
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=True, server_default=sa.func.now()
        ),
    )


def downgrade() -> None:
    op.drop_column("plan_generation_jobs", "updated_at")
