"""v1032: drop three orphaned tables (no rows in prod, no code references)

equity_metrics, registry_gap_tracker, and table_changelog were provisioned but
never wired up: a repo-wide grep finds zero reads/writes outside their own model
files, and a prod check confirmed 0 rows in all three. They are removed here, and
their dead model files deleted, per the "delete dead" cleanup mandate.

Reversible: downgrade recreates the three tables from their original schemas
(the definitions are inlined here since the models are being deleted). Global
ops tables — no tenant/PHI columns, so no RLS.

Revision ID: v1032_drop_orphan_tables
Revises: v1031_notifications_reference_type_index
Create Date: 2026-07-13
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = "v1032_drop_orphan_tables"
down_revision = "v1031_notifications_reference_type_index"
branch_labels = None
depends_on = None

_TABLES = ("equity_metrics", "registry_gap_tracker", "table_changelog")


def upgrade() -> None:
    existing = set(inspect(op.get_bind()).get_table_names())
    for tbl in _TABLES:
        if tbl in existing:
            op.drop_table(tbl)


def downgrade() -> None:
    existing = set(inspect(op.get_bind()).get_table_names())

    if "equity_metrics" not in existing:
        op.create_table(
            "equity_metrics",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("date", sa.Date(), nullable=False),
            sa.Column("period_type", sa.String(length=20), nullable=True),
            sa.Column("region_code", sa.String(length=50), nullable=True),
            sa.Column("region_type", sa.String(length=20), nullable=True),
            sa.Column("total_patients", sa.Integer(), nullable=True),
            sa.Column("active_patients", sa.Integer(), nullable=True),
            sa.Column("new_registrations", sa.Integer(), nullable=True),
            sa.Column("rural_patients", sa.Integer(), nullable=True),
            sa.Column("urban_patients", sa.Integer(), nullable=True),
            sa.Column("male_patients", sa.Integer(), nullable=True),
            sa.Column("female_patients", sa.Integer(), nullable=True),
            sa.Column("online_patients", sa.Integer(), nullable=True),
            sa.Column("offline_patients", sa.Integer(), nullable=True),
            sa.Column("uzbek_patients", sa.Integer(), nullable=True),
            sa.Column("russian_patients", sa.Integer(), nullable=True),
            sa.Column("age_18_30", sa.Integer(), nullable=True),
            sa.Column("age_31_50", sa.Integer(), nullable=True),
            sa.Column("age_51_65", sa.Integer(), nullable=True),
            sa.Column("age_65_plus", sa.Integer(), nullable=True),
            sa.Column("plan_completion_rate_rural", sa.Float(), nullable=True),
            sa.Column("plan_completion_rate_urban", sa.Float(), nullable=True),
            sa.Column("plan_completion_rate_male", sa.Float(), nullable=True),
            sa.Column("plan_completion_rate_female", sa.Float(), nullable=True),
            sa.Column("pain_reduction_rural", sa.Float(), nullable=True),
            sa.Column("pain_reduction_urban", sa.Float(), nullable=True),
            sa.Column("tug_improvement_rural", sa.Float(), nullable=True),
            sa.Column("tug_improvement_urban", sa.Float(), nullable=True),
            sa.Column("avg_time_to_first_session_rural", sa.Float(), nullable=True),
            sa.Column("avg_time_to_first_session_urban", sa.Float(), nullable=True),
            sa.Column("dropout_rate_rural", sa.Float(), nullable=True),
            sa.Column("dropout_rate_urban", sa.Float(), nullable=True),
            sa.Column("adverse_events_rural", sa.Integer(), nullable=True),
            sa.Column("adverse_events_urban", sa.Integer(), nullable=True),
            sa.Column("flare_rate_rural", sa.Float(), nullable=True),
            sa.Column("flare_rate_urban", sa.Float(), nullable=True),
            sa.Column("estimated_hospital_days_saved", sa.Integer(), nullable=True),
            sa.Column("estimated_specialist_consults_saved", sa.Integer(), nullable=True),
            sa.Column("cost_per_recovered_patient", sa.Float(), nullable=True),
            sa.Column("detailed_breakdown", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                onupdate=sa.func.now(),
            ),
        )
        op.create_index("ix_equity_metrics_date", "equity_metrics", ["date"])
        op.create_index("ix_equity_metrics_region_code", "equity_metrics", ["region_code"])
        op.create_index("ix_equity_metrics_region_type", "equity_metrics", ["region_type"])

    if "registry_gap_tracker" not in existing:
        op.create_table(
            "registry_gap_tracker",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("condition_icd10", sa.String(length=10), nullable=False),
            sa.Column("phase", sa.String(length=30), nullable=False),
            sa.Column("specialty", sa.String(length=50), nullable=True),
            sa.Column("gap_type", sa.String(length=30), nullable=False),
            sa.Column("detected_count", sa.Integer(), nullable=True),
            sa.Column("first_detected", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("last_detected", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("assigned_to", sa.String(length=100), nullable=True),
            sa.Column("status", sa.String(length=20), nullable=True),
            sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint("condition_icd10", "phase", "gap_type", name="uq_registry_gap"),
        )
        op.create_index(
            "ix_registry_gap_tracker_condition_icd10", "registry_gap_tracker", ["condition_icd10"]
        )

    if "table_changelog" not in existing:
        op.create_table(
            "table_changelog",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("table_name", sa.String(length=50), nullable=False),
            sa.Column("record_id", sa.Integer(), nullable=False),
            sa.Column("field_changed", sa.String(length=100), nullable=False),
            sa.Column("old_value", sa.Text(), nullable=True),
            sa.Column("new_value", sa.Text(), nullable=True),
            sa.Column("change_reason", sa.Text(), nullable=False),
            sa.Column("changed_by", sa.String(length=100), nullable=False),
            sa.Column("approved_by", sa.String(length=100), nullable=True),
            sa.Column("approval_status", sa.String(length=20), nullable=True),
            sa.Column("effective_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("changed_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("ix_table_changelog_table_name", "table_changelog", ["table_name"])
