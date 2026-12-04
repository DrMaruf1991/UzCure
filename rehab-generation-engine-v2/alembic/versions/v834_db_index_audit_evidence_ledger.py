"""v834: add evidence_ledger composite indexes.

Revision ID: v834_idx_audit_evidence_ledger
Revises: v833_db_index_audit_core_tables
Create Date: 2026-04-11
"""

from alembic import op
import sqlalchemy as sa


revision = "v834_idx_audit_evidence_ledger"
down_revision = "v833_db_index_audit_core_tables"
branch_labels = None
depends_on = None


def _has_index(table: str, index_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if table not in inspector.get_table_names():
        return False
    return any(idx.get("name") == index_name for idx in inspector.get_indexes(table))


def upgrade() -> None:
    if not _has_index("evidence_ledger", "ix_evidence_ledger_patient_generated_at"):
        op.create_index(
            "ix_evidence_ledger_patient_generated_at",
            "evidence_ledger",
            ["patient_id", "generated_at"],
            unique=False,
        )

    if not _has_index("evidence_ledger", "ix_evidence_ledger_review_generated_at"):
        op.create_index(
            "ix_evidence_ledger_review_generated_at",
            "evidence_ledger",
            ["requires_doctor_review", "generated_at"],
            unique=False,
        )


def downgrade() -> None:
    if _has_index("evidence_ledger", "ix_evidence_ledger_review_generated_at"):
        op.drop_index("ix_evidence_ledger_review_generated_at", table_name="evidence_ledger")

    if _has_index("evidence_ledger", "ix_evidence_ledger_patient_generated_at"):
        op.drop_index("ix_evidence_ledger_patient_generated_at", table_name="evidence_ledger")

