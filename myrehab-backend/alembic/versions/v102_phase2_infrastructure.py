"""Phase 2: Feature flags + LLM usage logs tables.

Revision ID: v102_phase2_infrastructure
Revises: v101_missing_tables
Create Date: 2026-02-09
"""
from alembic import op
import sqlalchemy as sa

revision = 'v102_phase2_infrastructure'
down_revision = 'v101_missing_tables'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Feature Flags
    op.execute("""
        CREATE TABLE IF NOT EXISTS feature_flags (
            id SERIAL PRIMARY KEY,
            name VARCHAR(100) UNIQUE NOT NULL,
            description TEXT,
            enabled BOOLEAN NOT NULL DEFAULT FALSE,
            rollout_percentage FLOAT DEFAULT 0.0,
            allowed_clinics TEXT,
            allowed_users TEXT,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_feature_flags_name ON feature_flags (name)")

    # LLM Usage Logs
    op.execute("""
        CREATE TABLE IF NOT EXISTS llm_usage_logs (
            id SERIAL PRIMARY KEY,
            user_id INTEGER,
            patient_id INTEGER,
            provider VARCHAR(50) NOT NULL,
            model VARCHAR(100) NOT NULL,
            endpoint VARCHAR(100),
            input_tokens INTEGER DEFAULT 0,
            output_tokens INTEGER DEFAULT 0,
            total_tokens INTEGER DEFAULT 0,
            estimated_cost_usd FLOAT DEFAULT 0.0,
            latency_ms INTEGER DEFAULT 0,
            success BOOLEAN DEFAULT TRUE,
            error_message TEXT,
            engine_version VARCHAR(20),
            failover_chain TEXT,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_llm_usage_logs_provider ON llm_usage_logs (provider)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_llm_usage_logs_user ON llm_usage_logs (user_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_llm_usage_logs_created ON llm_usage_logs (created_at)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS llm_usage_logs CASCADE")
    op.execute("DROP TABLE IF EXISTS feature_flags CASCADE")
