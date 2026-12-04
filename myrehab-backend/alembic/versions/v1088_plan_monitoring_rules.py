"""Persist executable monitoring rules.

Revision ID: v1088_plan_monitoring_rules
Revises: v1087_mdt_structured_outcomes
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "v1088_plan_monitoring_rules"
down_revision = "v1087_mdt_structured_outcomes"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "plan_monitoring_rules",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "plan_id",
            sa.Integer(),
            sa.ForeignKey("rehab_plans.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "clinic_id",
            sa.Integer(),
            sa.ForeignKey("clinics.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("dedupe_key", sa.String(300), nullable=False),
        sa.Column("parameter", sa.String(200), nullable=False),
        sa.Column("label", sa.String(300), nullable=False),
        sa.Column("indication", sa.Text(), nullable=False),
        sa.Column("unit", sa.String(100), nullable=False),
        sa.Column("cadence", sa.String(300), nullable=False),
        sa.Column("min_value", sa.Float()),
        sa.Column("max_value", sa.Float()),
        sa.Column("trend_window", sa.Integer(), nullable=False),
        sa.Column("trend_direction", sa.String(20), nullable=False),
        sa.Column("patient_action", sa.Text(), nullable=False),
        sa.Column("clinician_consequence", sa.Text(), nullable=False),
        sa.Column("evidence_ids", postgresql.JSON(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("plan_id", "dedupe_key", name="uq_plan_monitoring_rule"),
    )
    op.create_index("ix_plan_monitoring_rules_plan_id", "plan_monitoring_rules", ["plan_id"])
    op.create_index("ix_plan_monitoring_rules_patient_id", "plan_monitoring_rules", ["patient_id"])
    op.create_index("ix_plan_monitoring_rules_clinic_id", "plan_monitoring_rules", ["clinic_id"])


def downgrade():
    op.drop_table("plan_monitoring_rules")
