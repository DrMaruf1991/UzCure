"""v815: Ensure alerts schema compatibility with Alert model.

Revision ID: v815_alerts_schema_guard
Revises: v814_clinics_sequence_resync
Create Date: 2026-03-25
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "v815_alerts_schema_guard"
down_revision = "v814_clinics_sequence_resync"
branch_labels = None
depends_on = None


def _table_exists(table_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return table_name in inspector.get_table_names()


def _index_exists(table_name: str, index_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if table_name not in inspector.get_table_names():
        return False
    return any(idx["name"] == index_name for idx in inspector.get_indexes(table_name))


def upgrade() -> None:
    if not _table_exists("alerts"):
        return

    op.execute(sa.text("ALTER TABLE alerts ADD COLUMN IF NOT EXISTS type VARCHAR(50)"))
    op.execute(sa.text("ALTER TABLE alerts ADD COLUMN IF NOT EXISTS is_resolved BOOLEAN DEFAULT false"))
    op.execute(sa.text("ALTER TABLE alerts ADD COLUMN IF NOT EXISTS acknowledged_at TIMESTAMP"))
    op.execute(sa.text("ALTER TABLE alerts ADD COLUMN IF NOT EXISTS acknowledged_by INTEGER"))
    op.execute(sa.text("ALTER TABLE alerts ADD COLUMN IF NOT EXISTS resolved_at TIMESTAMP"))
    op.execute(sa.text("ALTER TABLE alerts ADD COLUMN IF NOT EXISTS resolved_by INTEGER"))

    op.execute(
        sa.text(
            """
            UPDATE alerts
            SET type = COALESCE(NULLIF(type, ''), alert_type, 'other')
            WHERE type IS NULL
            """
        )
    )
    op.execute(sa.text("UPDATE alerts SET is_resolved = COALESCE(is_resolved, is_read, false) WHERE is_resolved IS NULL"))

    op.alter_column("alerts", "type", existing_type=sa.String(length=50), nullable=False)
    op.alter_column("alerts", "is_resolved", existing_type=sa.Boolean(), nullable=False, server_default=sa.text("false"))

    if not _index_exists("alerts", "ix_alerts_patient_resolved_created"):
        op.create_index("ix_alerts_patient_resolved_created", "alerts", ["patient_id", "is_resolved", "created_at"], unique=False)
    if not _index_exists("alerts", "ix_alerts_patient_resolved_type"):
        op.create_index("ix_alerts_patient_resolved_type", "alerts", ["patient_id", "is_resolved", "type"], unique=False)


def downgrade() -> None:
    # Guard migration only; avoid destructive downgrade on live data.
    pass
