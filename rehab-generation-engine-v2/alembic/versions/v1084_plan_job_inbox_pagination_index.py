"""Index stable, bounded doctor Inbox pagination.

Revision ID: v1084_plan_job_inbox_pagination_index
Revises: v1083_dedupe_caregiver_alert_history

Built concurrently so adding the index cannot block plan-job writes on the live
clinical queue during a rolling deployment.
"""

from alembic import op


revision = "v1084_plan_job_inbox_pagination_index"
down_revision = "v1083_dedupe_caregiver_alert_history"
branch_labels = None
depends_on = None

INDEX_NAME = "ix_plan_jobs_doctor_clinic_status_created_id"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} "
            "ON plan_generation_jobs "
            "(doctor_id, clinic_id, status, created_at DESC, id DESC)"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME}")
