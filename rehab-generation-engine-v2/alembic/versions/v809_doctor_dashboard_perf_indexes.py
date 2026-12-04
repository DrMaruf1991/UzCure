"""v809: doctor dashboard performance indexes

Revision ID: v809_dash_perf_idx
Revises: v808_auth_schema_alignment
Create Date: 2026-03-23
"""

from alembic import op
import sqlalchemy as sa


revision = "v809_dash_perf_idx"
down_revision = "v808_auth_schema_alignment"
branch_labels = None
depends_on = None


def _inspector():
    return sa.inspect(op.get_bind())


def _has_table(table_name: str) -> bool:
    return table_name in _inspector().get_table_names()


def _has_index(table_name: str, index_name: str) -> bool:
    if not _has_table(table_name):
        return False
    return index_name in {idx["name"] for idx in _inspector().get_indexes(table_name)}


def _has_column(table_name: str, column_name: str) -> bool:
    if not _has_table(table_name):
        return False
    return column_name in {c["name"] for c in _inspector().get_columns(table_name)}


def _safe_create_index(index_name: str, table_name: str, columns: list[str]) -> None:
    if (
        _has_table(table_name)
        and not _has_index(table_name, index_name)
        and all(_has_column(table_name, col) for col in columns)
    ):
        op.create_index(index_name, table_name, columns, unique=False)


def upgrade() -> None:
    _safe_create_index(
        "ix_alerts_patient_resolved_created",
        "alerts",
        ["patient_id", "is_resolved", "created_at"],
    )
    _safe_create_index(
        "ix_alerts_patient_resolved_type",
        "alerts",
        ["patient_id", "is_resolved", "type"],
    )
    _safe_create_index(
        "ix_daily_tasks_patient_date_status",
        "daily_tasks",
        ["patient_id", "scheduled_date", "status"],
    )
    _safe_create_index(
        "ix_doctor_patient_doctor_clinic_status",
        "doctor_patient",
        ["doctor_id", "clinic_id", "status"],
    )
    _safe_create_index(
        "ix_rehab_plans_patient_clinic_current_status",
        "rehab_plans",
        ["patient_id", "clinic_id", "is_current_version", "status"],
    )
    _safe_create_index(
        "ix_rehab_plans_patient_clinic_current_approved_status",
        "rehab_plans",
        ["patient_id", "clinic_id", "is_current_version", "is_approved", "status"],
    )


def downgrade() -> None:
    # Drop in reverse dependency order
    op.drop_index("ix_rehab_plans_patient_clinic_current_approved_status", table_name="rehab_plans", if_exists=True)
    op.drop_index("ix_rehab_plans_patient_clinic_current_status", table_name="rehab_plans", if_exists=True)
    op.drop_index("ix_doctor_patient_doctor_clinic_status", table_name="doctor_patient", if_exists=True)
    op.drop_index("ix_daily_tasks_patient_date_status", table_name="daily_tasks", if_exists=True)
    op.drop_index("ix_alerts_patient_resolved_type", table_name="alerts", if_exists=True)
    op.drop_index("ix_alerts_patient_resolved_created", table_name="alerts", if_exists=True)
