"""v816: Ensure patient_medications schema compatibility with PatientMedication model.

Revision ID: v816_patient_meds_guard
Revises: v815_alerts_schema_guard
Create Date: 2026-03-25
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "v816_patient_meds_guard"
down_revision = "v815_alerts_schema_guard"
branch_labels = None
depends_on = None


def _table_exists(table_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return table_name in inspector.get_table_names()


def _existing_columns(table_name: str) -> set[str]:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if table_name not in inspector.get_table_names():
        return set()
    return {col["name"] for col in inspector.get_columns(table_name)}


def _index_exists(table_name: str, index_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if table_name not in inspector.get_table_names():
        return False
    return any(idx["name"] == index_name for idx in inspector.get_indexes(table_name))


def upgrade() -> None:
    if not _table_exists("patient_medications"):
        return

    op.execute(sa.text("ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS drug_name VARCHAR(200)"))
    op.execute(sa.text("ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS drug_class VARCHAR(100)"))
    op.execute(sa.text("ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS dose VARCHAR(100)"))

    cols = _existing_columns("patient_medications")
    if "medication_name" in cols:
        op.execute(
            sa.text(
                """
                UPDATE patient_medications
                SET drug_name = COALESCE(NULLIF(drug_name, ''), NULLIF(medication_name, ''), 'Unknown medication')
                WHERE drug_name IS NULL OR drug_name = ''
                """
            )
        )
    else:
        op.execute(
            sa.text(
                """
                UPDATE patient_medications
                SET drug_name = 'Unknown medication'
                WHERE drug_name IS NULL OR drug_name = ''
                """
            )
        )

    if "dosage" in cols:
        op.execute(
            sa.text(
                """
                UPDATE patient_medications
                SET dose = COALESCE(NULLIF(dose, ''), NULLIF(dosage, ''))
                WHERE (dose IS NULL OR dose = '') AND dosage IS NOT NULL
                """
            )
        )

    op.alter_column("patient_medications", "drug_name", existing_type=sa.String(length=200), nullable=False)

    if not _index_exists("patient_medications", "ix_patient_medications_patient_active"):
        op.create_index(
            "ix_patient_medications_patient_active",
            "patient_medications",
            ["patient_id", "is_active"],
            unique=False,
        )


def downgrade() -> None:
    # Guard migration only; avoid destructive downgrade on live data.
    pass
