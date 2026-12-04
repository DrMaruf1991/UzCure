"""FIX-6: Add monitoring_validation_status to rehab_plans

Track whether monitoring targets are deterministic (OUTCOME_SCALES) or AI-generated.

Revision ID: fix6_monitoring_val
Revises: v800_complete_audit_fixes
Create Date: 2026-03-16
"""
from alembic import op
import sqlalchemy as sa

# FIX_6

revision = "fix6_monitoring_val"
down_revision = "v800_complete_audit_fixes"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "rehab_plans",
        sa.Column(
            "monitoring_validation_status",
            sa.String(30),
            nullable=True,
            server_default="NOT_APPLICABLE",
            comment="FIX-6: DETERMINISTIC | AI_UNVERIFIED | MIXED | NOT_APPLICABLE"
        )
    )
    op.create_index(
        "ix_rehab_plans_monitoring_val",
        "rehab_plans",
        ["monitoring_validation_status"],
    )


def downgrade():
    op.drop_index("ix_rehab_plans_monitoring_val", table_name="rehab_plans")
    op.drop_column("rehab_plans", "monitoring_validation_status")
