"""v944: cancellation_reason column on plan_generation_jobs.

DELETE /api/plans/v2/jobs/{id} sets status='cancelled'. Without a reason
column, ops cannot distinguish doctor-cancelled (intentional) from
auto-cancelled (e.g., shutdown signal). This column captures the why.

Revision ID: v944_plan_jobs_cancel_reason
Revises: v943_plan_jobs_fk
Create Date: 2026-05-05
"""
import sqlalchemy as sa
from alembic import op


revision = "v944_plan_jobs_cancel_reason"
down_revision = "v943_plan_jobs_fk"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "plan_generation_jobs",
        sa.Column("cancellation_reason", sa.String(length=200), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("plan_generation_jobs", "cancellation_reason")
