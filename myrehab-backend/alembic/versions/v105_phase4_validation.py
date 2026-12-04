"""Phase 4: Zero-hallucination + SaMD audit fields.

Revision ID: v105_phase4_validation
Revises: v104_phase3_universal
Create Date: 2026-02-09
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import text

revision = 'v105_phase4_validation'
down_revision = 'v104_phase3_universal'
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()

    # Add hallucination_score to rehab_plans
    result = conn.execute(text(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name='rehab_plans' AND column_name='hallucination_score'"
    ))
    if not result.fetchone():
        op.execute("ALTER TABLE rehab_plans ADD COLUMN hallucination_score FLOAT")
        op.execute("ALTER TABLE rehab_plans ADD COLUMN hallucination_report JSONB")
        op.execute("ALTER TABLE rehab_plans ADD COLUMN requires_review BOOLEAN DEFAULT FALSE")
        op.execute("ALTER TABLE rehab_plans ADD COLUMN reviewed_by_id INTEGER")
        op.execute("ALTER TABLE rehab_plans ADD COLUMN reviewed_at TIMESTAMP WITH TIME ZONE")

    # Add audit_id reference to rehab_plans
    result = conn.execute(text(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name='rehab_plans' AND column_name='audit_id'"
    ))
    if not result.fetchone():
        op.execute("ALTER TABLE rehab_plans ADD COLUMN audit_id VARCHAR(36)")

    # Index for pending reviews
    op.execute("CREATE INDEX IF NOT EXISTS ix_plans_review ON rehab_plans (requires_review) WHERE requires_review = TRUE")


def downgrade() -> None:
    op.execute("ALTER TABLE rehab_plans DROP COLUMN IF EXISTS hallucination_score")
    op.execute("ALTER TABLE rehab_plans DROP COLUMN IF EXISTS hallucination_report")
    op.execute("ALTER TABLE rehab_plans DROP COLUMN IF EXISTS requires_review")
    op.execute("ALTER TABLE rehab_plans DROP COLUMN IF EXISTS reviewed_by_id")
    op.execute("ALTER TABLE rehab_plans DROP COLUMN IF EXISTS reviewed_at")
    op.execute("ALTER TABLE rehab_plans DROP COLUMN IF EXISTS audit_id")
    op.execute("DROP INDEX IF EXISTS ix_plans_review")
