"""v929: Add cost_usd column to ai_audit_logs for per-request cost governance

Revision ID: v929_add_cost_usd_ai_audit_logs
Revises: v928_doctor_education_v4_cols
Create Date: 2026-04-27
"""
from alembic import op
import sqlalchemy as sa

revision = "v929_add_cost_usd_ai_audit_logs"
down_revision = "v928_doctor_education_v4_cols"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ai_audit_logs",
        sa.Column("cost_usd", sa.Float(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("ai_audit_logs", "cost_usd")
