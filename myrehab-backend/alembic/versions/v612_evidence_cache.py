"""v612_evidence_cache — Offline-first evidence store

Revision ID: v612_evidence_cache
Revises: v611_pgvector
Create Date: 2026-02-18

Adds evidence_cache table for pre-ingested PubMed results.
Plan generation reads from here (0ms) instead of live PubMed API (5-15s).
"""
from alembic import op
import sqlalchemy as sa


revision = "v612_evidence_cache"
down_revision = "v611_pgvector"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE IF NOT EXISTS evidence_cache (
            id SERIAL PRIMARY KEY,
            condition VARCHAR(255) NOT NULL,
            intervention VARCHAR(255) NOT NULL,
            lookup_key VARCHAR(64) UNIQUE NOT NULL,
            results_json JSONB DEFAULT '[]',
            result_count INTEGER DEFAULT 0,
            evidence_level VARCHAR(1) DEFAULT 'C',
            evidence_confidence VARCHAR(20) DEFAULT 'Limited',
            sr_count INTEGER DEFAULT 0,
            rct_count INTEGER DEFAULT 0,
            prompt_text TEXT,
            source VARCHAR(20) DEFAULT 'pubmed',
            refreshed_at TIMESTAMPTZ DEFAULT now(),
            created_at TIMESTAMPTZ DEFAULT now(),
            is_active BOOLEAN DEFAULT true
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_ec_condition ON evidence_cache (condition)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_ec_intervention ON evidence_cache (intervention)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_ec_lookup ON evidence_cache (lookup_key)")
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_ec_cond_interv 
        ON evidence_cache (condition, intervention)
    """)


def downgrade():
    op.execute("DROP TABLE IF EXISTS evidence_cache CASCADE")
