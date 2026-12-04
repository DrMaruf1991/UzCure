"""v945: tenancy denormalization batch 1 of 3 — patient-scoped tables.

Adds `clinic_id` (nullable initially, backfilled from patients.clinic_id,
indexed) to 10 patient-bound tables that previously relied on implicit join.
After backfill, app code transitions to direct `WHERE clinic_id = :tenant`
filtering. NOT NULL constraint is applied in a follow-up migration after
all callers are updated (out of scope for this migration).

Tables in batch 1:
  patient_medications, patient_allergies, patient_lab_results,
  patient_vital_signs, patient_consent_records, patient_goals,
  patient_education_cards, patient_education_progress,
  patient_learning_stats, patient_analytics_daily

Revision ID: v945_tenancy_denorm_batch1
Revises: v944_plan_jobs_cancel_reason
Create Date: 2026-05-05
"""
import sqlalchemy as sa
from alembic import op


revision = "v945_tenancy_denorm_batch1"
down_revision = "v944_plan_jobs_cancel_reason"
branch_labels = None
depends_on = None


_BATCH_TABLES = (
    "patient_medications",
    "patient_allergies",
    "patient_lab_results",
    "patient_vital_signs",
    "patient_consent_records",
    "patient_goals",
    "patient_education_cards",
    "patient_education_progress",
    "patient_learning_stats",
    "patient_analytics_daily",
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    for tbl in _BATCH_TABLES:
        if tbl not in existing_tables:
            continue
        op.add_column(tbl, sa.Column("clinic_id", sa.Integer(), nullable=True))
        op.create_foreign_key(
            f"{tbl}_clinic_id_fkey",
            tbl,
            "clinics",
            ["clinic_id"],
            ["id"],
            ondelete="CASCADE",
        )
        op.create_index(f"ix_{tbl}_clinic_id", tbl, ["clinic_id"])
        # Backfill from patients.clinic_id via patient_id join.
        op.execute(
            sa.text(
                f"""
                UPDATE {tbl} t
                   SET clinic_id = p.clinic_id
                  FROM patients p
                 WHERE t.patient_id = p.id
                   AND t.clinic_id IS NULL
                """
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    for tbl in reversed(_BATCH_TABLES):
        if tbl not in existing_tables:
            continue
        op.drop_index(f"ix_{tbl}_clinic_id", table_name=tbl)
        op.drop_constraint(f"{tbl}_clinic_id_fkey", tbl, type_="foreignkey")
        op.drop_column(tbl, "clinic_id")
