"""Phase 3: Universal platform — sync_versions, coverage fields.

Revision ID: v104_phase3_universal
Revises: v103_zero_hardcoding
Create Date: 2026-02-09
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import text

revision = 'v104_phase3_universal'
down_revision = 'v103_zero_hardcoding'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Sync versions table for offline-first
    op.execute("""
        CREATE TABLE IF NOT EXISTS sync_versions (
            id SERIAL PRIMARY KEY,
            table_name VARCHAR(100) NOT NULL,
            record_id INTEGER NOT NULL,
            operation VARCHAR(10) NOT NULL,
            version INTEGER NOT NULL,
            data_hash VARCHAR(64),
            user_id INTEGER,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_sync_version ON sync_versions (version)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_sync_table ON sync_versions (table_name)")

    # Add coverage_score to rehab_plans if not exists
    conn = op.get_bind()
    result = conn.execute(text(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name='rehab_plans' AND column_name='coverage_score'"
    ))
    if not result.fetchone():
        op.execute("ALTER TABLE rehab_plans ADD COLUMN coverage_score FLOAT")
        op.execute("ALTER TABLE rehab_plans ADD COLUMN provider_used VARCHAR(50)")
        op.execute("ALTER TABLE rehab_plans ADD COLUMN specialty_detected VARCHAR(50)")
        op.execute("ALTER TABLE rehab_plans ADD COLUMN discovery_tier INTEGER")

    # Add coverage_score to exercise_library if not exists
    result = conn.execute(text(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name='exercise_library' AND column_name='icd11_codes'"
    ))
    if not result.fetchone():
        op.execute("ALTER TABLE exercise_library ADD COLUMN icd11_codes JSONB")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS sync_versions CASCADE")
    op.execute("ALTER TABLE rehab_plans DROP COLUMN IF EXISTS coverage_score")
    op.execute("ALTER TABLE rehab_plans DROP COLUMN IF EXISTS provider_used")
    op.execute("ALTER TABLE rehab_plans DROP COLUMN IF EXISTS specialty_detected")
    op.execute("ALTER TABLE rehab_plans DROP COLUMN IF EXISTS discovery_tier")
    op.execute("ALTER TABLE exercise_library DROP COLUMN IF EXISTS icd11_codes")
