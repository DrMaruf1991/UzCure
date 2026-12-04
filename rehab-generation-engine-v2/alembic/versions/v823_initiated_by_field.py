"""v823: Add initiated_by field to doctor_clinic_memberships

This field tracks who initiated the membership:
- "admin": Clinic admin invited/added the doctor directly
- "doctor": Doctor requested to join the clinic

Revision ID: v823_initiated_by_field
Revises: v822_fix_missing_columns
Create Date: 2026-03-31 10:24:00
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = "v823_initiated_by_field"
down_revision = "v822_fix_missing_columns"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)

    # Add initiated_by column to doctor_clinic_memberships
    if "doctor_clinic_memberships" in inspector.get_table_names():
        existing = [c["name"] for c in inspector.get_columns("doctor_clinic_memberships")]
        
        if "initiated_by" not in existing:
            op.add_column(
                "doctor_clinic_memberships",
                sa.Column("initiated_by", sa.String(20), nullable=False, server_default="admin")
            )
            print("[OK] Added initiated_by column to doctor_clinic_memberships")
        else:
            print("[SKIP] Column initiated_by already exists in doctor_clinic_memberships")


def downgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)

    if "doctor_clinic_memberships" in inspector.get_table_names():
        existing = [c["name"] for c in inspector.get_columns("doctor_clinic_memberships")]
        
        if "initiated_by" in existing:
            op.drop_column("doctor_clinic_memberships", "initiated_by")
            print("[OK] Removed initiated_by column from doctor_clinic_memberships")
