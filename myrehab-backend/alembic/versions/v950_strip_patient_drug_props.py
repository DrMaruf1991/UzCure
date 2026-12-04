"""v950: strip drug-property columns from patient_medications.

Drug properties (`affects_balance`, `bleeding_risk_notes`, `rehab_precautions`,
etc.) belong in `medication_rules` (universal store), not on per-patient
medication rows. Stage J admin oracle UI is the canonical surface for
those properties going forward.

This migration drops 18 derived columns. Backups of the dropped data are
NOT taken — values were never authoritative (medication_rules is). Apply
ONLY after Stage J ships and admins confirm `medication_rules` covers
every drug currently in the patient_medications table.

Revision ID: v950_strip_patient_drug_props
Revises: v949_split_rehab_plans
Create Date: 2026-05-05
"""
import sqlalchemy as sa
from alembic import op


revision = "v950_strip_patient_drug_props"
down_revision = "v949_split_rehab_plans"
branch_labels = None
depends_on = None


_DROP_COLUMNS = (
    "affects_balance",
    "affects_bleeding_risk",
    "affects_blood_pressure",
    "affects_exercise_tolerance",
    "affects_healing",
    "affects_heart_rate",
    "bleeding_risk_notes",
    "cardiovascular_notes",
    "exercise_tolerance_notes",
    "fall_risk_notes",
    "healing_notes",
    "monitoring_parameters",
    "patient_explanation",
    "patient_watch_for",
    "red_flags",
    "rehab_precautions",
    "rehab_risk_level",
    "guideline_supported",
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing = {c["name"] for c in inspector.get_columns("patient_medications")}
    for col in _DROP_COLUMNS:
        if col in existing:
            op.drop_column("patient_medications", col)


def downgrade() -> None:
    # Recreate as nullable text/boolean placeholders. Original data is lost.
    bool_cols = {
        "affects_balance",
        "affects_bleeding_risk",
        "affects_blood_pressure",
        "affects_exercise_tolerance",
        "affects_healing",
        "affects_heart_rate",
        "guideline_supported",
    }
    for col in _DROP_COLUMNS:
        if col in bool_cols:
            op.add_column(
                "patient_medications", sa.Column(col, sa.Boolean(), nullable=True)
            )
        elif col == "rehab_risk_level":
            op.add_column(
                "patient_medications",
                sa.Column(col, sa.String(length=20), nullable=True),
            )
        else:
            op.add_column(
                "patient_medications", sa.Column(col, sa.Text(), nullable=True)
            )
