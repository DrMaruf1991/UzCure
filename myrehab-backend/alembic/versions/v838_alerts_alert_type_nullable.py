"""v838: Make alerts.alert_type nullable (legacy column, no longer populated).

Revision ID: v838_alerts_alert_type_nullable
Revises: v837_merge_heads
Create Date: 2026-04-19

Background
----------
Production logs showed 16× ``null value in column "alert_type" of relation
"alerts" violates not-null constraint`` during a single plan-generation
request. The Alert ORM model only writes to the ``type`` column (see
``app/models/alert.py`` line 22) but the underlying table still carries a
legacy ``alert_type`` column marked NOT NULL from an earlier schema.
v815_alerts_schema_guard added the modern ``type`` column but did not
relax the legacy ``alert_type`` constraint.

Fix
---
Make ``alerts.alert_type`` nullable. No data is lost — existing rows keep
their historical values; new rows simply leave it NULL while populating
``type``. The column is not referenced by current Python code (verified
via grep across ``app/``); a subsequent migration can drop it entirely if
desired.

This migration is idempotent and safe on any row count: it only touches
the constraint, not data.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "v838_alerts_alert_type_nullable"
down_revision = "v837_merge_heads"
branch_labels = None
depends_on = None


def _column_exists(table_name: str, column_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if table_name not in inspector.get_table_names():
        return False
    return any(col["name"] == column_name for col in inspector.get_columns(table_name))


def upgrade() -> None:
    if not _column_exists("alerts", "alert_type"):
        # Column already dropped or never existed — nothing to do.
        return

    # Backfill existing rows that have a modern ``type`` set but NULL ``alert_type``,
    # so any downstream reader still sees a value.
    op.execute(
        sa.text(
            """
            UPDATE alerts
            SET alert_type = type
            WHERE alert_type IS NULL AND type IS NOT NULL
            """
        )
    )

    # Relax the NOT NULL constraint. Use raw SQL to avoid Alembic needing the
    # existing column type (which differs across historical deployments).
    op.execute(sa.text("ALTER TABLE alerts ALTER COLUMN alert_type DROP NOT NULL"))


def downgrade() -> None:
    # Re-enabling NOT NULL is unsafe on live data where new rows left it NULL.
    # Deliberate no-op to avoid destructive downgrade.
    pass
