"""Merge remaining Alembic heads into single linear history.

The migration history accumulated 8 unmerged heads from parallel
development streams. All DDL from these branches has already been
applied to production (via create_all() or direct execution).

This merge migration performs NO schema changes — it only unifies
the revision graph so `alembic upgrade head` resolves to one target.

Heads being merged:
  1. v700_catchup_32_tables  — Main chain (32 catch-up tables)
  2. v098_med11_audit_logs   — audit log side branch

Revision ID: v701_merge_heads
Revises: v700_catchup_32_tables, v098_med11_audit_logs
Create Date: 2026-02-21
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers
revision = 'v701_merge_heads'
down_revision = (
    'v700_catchup_32_tables',
    'v098_med11_audit_logs',
)
branch_labels = None
depends_on = None


def upgrade() -> None:
    """No schema changes — merge only."""
    pass


def downgrade() -> None:
    """No schema changes — merge only."""
    pass
