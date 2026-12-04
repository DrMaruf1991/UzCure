"""add nurse_visits.started_at (visit start timestamp)

The start endpoint previously assigned visit.actual_start_time, which is NOT a
mapped column, so the start time was silently dropped. This adds a real
started_at column; the endpoint now writes it. Additive + nullable (expand-safe).

Revision ID: v1002_nurse_visit_started_at
Revises: v1001_merge_heads
Create Date: 2026-06-13
"""
from alembic import op
import sqlalchemy as sa

revision = "v1002_nurse_visit_started_at"
down_revision = "v1001_merge_heads"
branch_labels = None
depends_on = None


def _has_column(table, column):
    bind = op.get_bind()
    insp = sa.inspect(bind)
    try:
        cols = [c["name"] for c in insp.get_columns(table)]
    except Exception:
        return False
    return column in cols


def upgrade() -> None:
    # Idempotent: only add if missing (table may have been built by create_all
    # in some environments, which already includes the column from the model).
    if not _has_column("nurse_visits", "started_at"):
        op.add_column("nurse_visits", sa.Column("started_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    if _has_column("nurse_visits", "started_at"):
        op.drop_column("nurse_visits", "started_at")
