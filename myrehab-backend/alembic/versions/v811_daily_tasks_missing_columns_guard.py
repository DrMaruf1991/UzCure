"""v811: Guard-add missing daily_tasks columns used by API/models.

Revision ID: v811_daily_tasks_guard
Revises: 3059283a65eb
Create Date: 2026-03-24
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "v811_daily_tasks_guard"
down_revision = "3059283a65eb"
branch_labels = None
depends_on = None


def _table_exists(table_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return table_name in inspector.get_table_names()


def _column_exists(table_name: str, column_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if table_name not in inspector.get_table_names():
        return False
    columns = [col["name"] for col in inspector.get_columns(table_name)]
    return column_name in columns


def _index_exists(table_name: str, index_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if table_name not in inspector.get_table_names():
        return False
    return any(idx["name"] == index_name for idx in inspector.get_indexes(table_name))


def upgrade() -> None:
    if not _table_exists("daily_tasks"):
        return

    if not _column_exists("daily_tasks", "prescribed_sets"):
        op.add_column("daily_tasks", sa.Column("prescribed_sets", sa.Integer(), server_default=sa.text("3"), nullable=True))

    if not _column_exists("daily_tasks", "prescribed_reps"):
        op.add_column("daily_tasks", sa.Column("prescribed_reps", sa.Integer(), server_default=sa.text("10"), nullable=True))

    if not _column_exists("daily_tasks", "prescribed_duration_minutes"):
        op.add_column("daily_tasks", sa.Column("prescribed_duration_minutes", sa.Integer(), nullable=True))

    if not _column_exists("daily_tasks", "completed_sets"):
        op.add_column("daily_tasks", sa.Column("completed_sets", sa.Integer(), nullable=True))

    if not _column_exists("daily_tasks", "completed_reps"):
        op.add_column("daily_tasks", sa.Column("completed_reps", sa.Integer(), nullable=True))

    if not _column_exists("daily_tasks", "pain_level_before"):
        op.add_column("daily_tasks", sa.Column("pain_level_before", sa.Integer(), nullable=True))

    if not _column_exists("daily_tasks", "pain_level_after"):
        op.add_column("daily_tasks", sa.Column("pain_level_after", sa.Integer(), nullable=True))

    if not _column_exists("daily_tasks", "difficulty_rating"):
        op.add_column("daily_tasks", sa.Column("difficulty_rating", sa.Integer(), nullable=True))

    if not _index_exists("daily_tasks", "ix_daily_tasks_patient_date"):
        op.create_index("ix_daily_tasks_patient_date", "daily_tasks", ["patient_id", "scheduled_date"])


def downgrade() -> None:
    # Guard migration only; avoid destructive downgrade on shared environments.
    pass
