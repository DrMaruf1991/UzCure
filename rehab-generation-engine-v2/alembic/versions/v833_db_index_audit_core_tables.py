"""v833: add composite indexes for rehab_plans and daily_tasks.

Revision ID: v833_db_index_audit_core_tables
Revises: db3fb3000b46
Create Date: 2026-04-11
"""

from alembic import op
import sqlalchemy as sa


revision = "v833_db_index_audit_core_tables"
down_revision = "db3fb3000b46"
branch_labels = None
depends_on = None


def _has_index(table: str, index_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if table not in inspector.get_table_names():
        return False
    return any(idx.get("name") == index_name for idx in inspector.get_indexes(table))


def upgrade() -> None:
    if not _has_index("rehab_plans", "ix_rehab_plans_doctor_status_created_at"):
        op.create_index(
            "ix_rehab_plans_doctor_status_created_at",
            "rehab_plans",
            ["doctor_id", "status", "created_at"],
            unique=False,
        )

    if not _has_index("rehab_plans", "ix_rehab_plans_patient_status_current_created_at"):
        op.create_index(
            "ix_rehab_plans_patient_status_current_created_at",
            "rehab_plans",
            ["patient_id", "status", "is_current_version", "created_at"],
            unique=False,
        )

    if not _has_index("daily_tasks", "ix_daily_tasks_patient_plan_date_status"):
        op.create_index(
            "ix_daily_tasks_patient_plan_date_status",
            "daily_tasks",
            ["patient_id", "plan_id", "scheduled_date", "status"],
            unique=False,
        )


def downgrade() -> None:
    if _has_index("daily_tasks", "ix_daily_tasks_patient_plan_date_status"):
        op.drop_index("ix_daily_tasks_patient_plan_date_status", table_name="daily_tasks")

    if _has_index("rehab_plans", "ix_rehab_plans_patient_status_current_created_at"):
        op.drop_index("ix_rehab_plans_patient_status_current_created_at", table_name="rehab_plans")

    if _has_index("rehab_plans", "ix_rehab_plans_doctor_status_created_at"):
        op.drop_index("ix_rehab_plans_doctor_status_created_at", table_name="rehab_plans")

