"""v937: add rehab_impact_uz/ru columns to rehab_ddi_pairs and drug_diagnosis_alerts.

Drug safety descriptions surfaced to the doctor UI (DDI rationale, drug-diagnosis
alert title) were stored English-only. Multi-tenant deployments default to UZ/RU
locales; the doctor-facing card was leaking English clinical text into translated
plans. This migration adds nullable text columns so the seed loader and oracle
can serve the locale that matches the plan's output_language.

Revision ID: v937_drug_safety_i18n_columns
Revises: v936_provider_topups_user_fk
Create Date: 2026-05-05
"""
import sqlalchemy as sa
from alembic import op


revision = "v937_drug_safety_i18n_columns"
down_revision = "v936_provider_topups_user_fk"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "rehab_ddi_pairs",
        sa.Column("rehab_impact_uz", sa.Text(), nullable=True),
    )
    op.add_column(
        "rehab_ddi_pairs",
        sa.Column("rehab_impact_ru", sa.Text(), nullable=True),
    )
    op.add_column(
        "drug_diagnosis_alerts",
        sa.Column("rehab_impact_uz", sa.Text(), nullable=True),
    )
    op.add_column(
        "drug_diagnosis_alerts",
        sa.Column("rehab_impact_ru", sa.Text(), nullable=True),
    )
    op.add_column(
        "drug_diagnosis_alerts",
        sa.Column("alert_title_uz", sa.Text(), nullable=True),
    )
    op.add_column(
        "drug_diagnosis_alerts",
        sa.Column("alert_title_ru", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("drug_diagnosis_alerts", "alert_title_ru")
    op.drop_column("drug_diagnosis_alerts", "alert_title_uz")
    op.drop_column("drug_diagnosis_alerts", "rehab_impact_ru")
    op.drop_column("drug_diagnosis_alerts", "rehab_impact_uz")
    op.drop_column("rehab_ddi_pairs", "rehab_impact_ru")
    op.drop_column("rehab_ddi_pairs", "rehab_impact_uz")
