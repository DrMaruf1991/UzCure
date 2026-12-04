"""v942: clinic_id on llm_usage_logs.

Plan_v2 worker writes to llm_usage_logs on every generation. Without
clinic_id, per-clinic cost reporting is impossible and the row is
non-tenant-filterable. Backfilled to NULL for legacy rows; new rows must
populate.

Revision ID: v942_llm_usage_logs_tenancy
Revises: v941_ai_suggested_promotion_link
Create Date: 2026-05-05
"""
import sqlalchemy as sa
from alembic import op


revision = "v942_llm_usage_logs_tenancy"
down_revision = "v941_ai_suggested_promotion_link"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "llm_usage_logs", sa.Column("clinic_id", sa.Integer(), nullable=True)
    )
    op.create_foreign_key(
        "llm_usage_logs_clinic_id_fkey",
        "llm_usage_logs",
        "clinics",
        ["clinic_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_llm_usage_logs_clinic", "llm_usage_logs", ["clinic_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_llm_usage_logs_clinic", table_name="llm_usage_logs")
    op.drop_constraint(
        "llm_usage_logs_clinic_id_fkey", "llm_usage_logs", type_="foreignkey"
    )
    op.drop_column("llm_usage_logs", "clinic_id")
