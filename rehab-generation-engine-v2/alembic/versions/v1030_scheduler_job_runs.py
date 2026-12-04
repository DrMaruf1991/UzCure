"""v1030: scheduler_job_runs — durable observability for the background scheduler

Creates the run ledger written by the APScheduler event listener (one row per
job execution / error / miss), so job liveness and failures are durably
queryable (GET /api/scheduler/runs) instead of living only in ephemeral logs.
Global ops table — no tenant/PHI columns, so no RLS.

Revision ID: v1030_scheduler_job_runs
Revises: v1029_drop_dead_medication_schedules
Create Date: 2026-07-10
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = "v1030_scheduler_job_runs"
down_revision = "v1029_drop_dead_medication_schedules"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    if "scheduler_job_runs" in set(inspect(conn).get_table_names()):
        return
    op.create_table(
        "scheduler_job_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("job_id", sa.String(length=120), nullable=False),
        sa.Column("job_name", sa.String(length=200), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("scheduled_run_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "recorded_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
    )
    op.create_index("ix_scheduler_job_runs_job_id", "scheduler_job_runs", ["job_id"])
    op.create_index("ix_scheduler_job_runs_status", "scheduler_job_runs", ["status"])
    op.create_index("ix_scheduler_job_runs_recorded_at", "scheduler_job_runs", ["recorded_at"])


def downgrade() -> None:
    op.drop_table("scheduler_job_runs")
