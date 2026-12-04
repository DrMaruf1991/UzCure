"""Add encrypted forensic trace storage for failed plan jobs.

Revision ID: v1093_plan_job_failure_trace
Revises: v1092_widen_plan_job_status
"""

from alembic import op
import sqlalchemy as sa


revision = "v1093_plan_job_failure_trace"
down_revision = "v1092_widen_plan_job_status"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "plan_generation_jobs",
        sa.Column("failure_trace_json", sa.LargeBinary(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("plan_generation_jobs", "failure_trace_json")
