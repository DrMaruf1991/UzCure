"""Add missing RehabPlan columns: safety_verdict, firewall_passed, output_language

Revision ID: v610c_rehab_plan_missing_columns
Revises: v610b_exercise_library_enhance
Create Date: 2026-02-18

P2-10 FIX: These columns exist in the model and plan_save.py writes to them,
but were added manually to production DB (stamped at v096). This migration
ensures fresh deploys and CI/CD work correctly.
"""
from alembic import op
import sqlalchemy as sa

revision = 'v610c_rehab_plan_missing_columns'
down_revision = 'v610b_exercise_library_enhance'
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()

    # Check each column before adding (idempotent for existing production DB)
    inspector = sa.inspect(conn)
    existing = [c["name"] for c in inspector.get_columns("rehab_plans")]

    if "safety_verdict" not in existing:
        op.add_column("rehab_plans", sa.Column("safety_verdict", sa.String(20), nullable=True))

    if "firewall_passed" not in existing:
        op.add_column("rehab_plans", sa.Column("firewall_passed", sa.Boolean(), nullable=True))

    if "output_language" not in existing:
        op.add_column("rehab_plans", sa.Column("output_language", sa.String(5), nullable=False, server_default="en"))


def downgrade() -> None:
    op.drop_column("rehab_plans", "output_language")
    op.drop_column("rehab_plans", "firewall_passed")
    op.drop_column("rehab_plans", "safety_verdict")
