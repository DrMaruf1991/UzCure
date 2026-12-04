"""Add is_active column to mesh_mapping_cache

Revision ID: v704_mesh_is_active
Create Date: 2026-02-28
"""
from alembic import op
import sqlalchemy as sa

revision = 'v704_mesh_is_active'
down_revision = 'v703_evidence_v3_new_tables'  # P0-3 FIX: was None (disconnected root)
branch_labels = None
depends_on = None


def upgrade() -> None:
    # idempotent fix: column already existed in DB
    from sqlalchemy import inspect, text
    conn = op.get_bind()
    cols = [c["name"] for c in inspect(conn).get_columns("mesh_mapping_cache")]
    if "is_active" not in cols:
        op.add_column(
        'mesh_mapping_cache',
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.text('true'))
    )


def downgrade() -> None:
    op.drop_column('mesh_mapping_cache', 'is_active')
