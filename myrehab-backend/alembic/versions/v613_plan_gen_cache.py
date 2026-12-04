"""P0-3 FIX: Create plan_generation_cache table for idempotency L2 cache.

Revision ID: v613_plan_gen_cache
Revises: v612_evidence_cache
Create Date: 2026-02-19
"""
from alembic import op
import sqlalchemy as sa

revision = "v613_plan_gen_cache"
down_revision = "v612_evidence_cache"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS plan_generation_cache (
            id SERIAL PRIMARY KEY,
            idempotency_key VARCHAR(32) NOT NULL,
            user_id INTEGER NOT NULL,
            response_json TEXT NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            expires_at TIMESTAMP WITH TIME ZONE NOT NULL
        )
    """)
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_plan_gen_cache_key ON plan_generation_cache (idempotency_key)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_plan_gen_cache_user ON plan_generation_cache (user_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_plan_gen_cache_expires ON plan_generation_cache (expires_at)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_plan_cache_key_expires ON plan_generation_cache (idempotency_key, expires_at)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS plan_generation_cache")
