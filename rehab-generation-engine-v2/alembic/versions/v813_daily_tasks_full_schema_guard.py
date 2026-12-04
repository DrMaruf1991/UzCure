"""v813: Ensure full daily_tasks schema compatibility with DailyTask model.

Revision ID: v813_daily_tasks_full_guard
Revises: v812_merge_v810_v811
Create Date: 2026-03-24
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "v813_daily_tasks_full_guard"
down_revision = "v812_merge_v810_v811"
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

    required_columns: list[tuple[str, sa.Column]] = [
        ("exercise_description", sa.Column("exercise_description", sa.Text(), nullable=True)),
        ("prescribed_sets", sa.Column("prescribed_sets", sa.Integer(), server_default=sa.text("3"), nullable=True)),
        ("prescribed_reps", sa.Column("prescribed_reps", sa.Integer(), server_default=sa.text("10"), nullable=True)),
        ("prescribed_hold_seconds", sa.Column("prescribed_hold_seconds", sa.Integer(), nullable=True)),
        ("prescribed_duration_minutes", sa.Column("prescribed_duration_minutes", sa.Integer(), nullable=True)),
        ("exercise_video_url", sa.Column("exercise_video_url", sa.String(500), nullable=True)),
        ("exercise_thumbnail_url", sa.Column("exercise_thumbnail_url", sa.String(500), nullable=True)),
        ("video_source", sa.Column("video_source", sa.String(200), nullable=True)),
        ("video_evidence_level", sa.Column("video_evidence_level", sa.String(20), nullable=True)),
        ("stop_if_pain_exceeds", sa.Column("stop_if_pain_exceeds", sa.Integer(), server_default=sa.text("7"), nullable=True)),
        ("precautions", sa.Column("precautions", sa.Text(), nullable=True)),
        ("contraindications", sa.Column("contraindications", sa.Text(), nullable=True)),
        ("status", sa.Column("status", sa.String(20), server_default=sa.text("'pending'"), nullable=True)),
        ("is_completed", sa.Column("is_completed", sa.Boolean(), server_default=sa.text("false"), nullable=True)),
        ("completed_sets", sa.Column("completed_sets", sa.Integer(), nullable=True)),
        ("completed_reps", sa.Column("completed_reps", sa.Integer(), nullable=True)),
        ("pain_level_before", sa.Column("pain_level_before", sa.Integer(), nullable=True)),
        ("pain_level_after", sa.Column("pain_level_after", sa.Integer(), nullable=True)),
        ("difficulty_rating", sa.Column("difficulty_rating", sa.Integer(), nullable=True)),
        ("patient_notes", sa.Column("patient_notes", sa.Text(), nullable=True)),
        ("red_flag_triggered", sa.Column("red_flag_triggered", sa.Boolean(), server_default=sa.text("false"), nullable=True)),
        ("red_flag_reason", sa.Column("red_flag_reason", sa.String(300), nullable=True)),
        ("red_flag_acknowledged", sa.Column("red_flag_acknowledged", sa.Boolean(), server_default=sa.text("false"), nullable=True)),
        ("red_flag_acknowledged_at", sa.Column("red_flag_acknowledged_at", sa.DateTime(timezone=True), nullable=True)),
        ("created_at", sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=True)),
        ("updated_at", sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=True)),
        ("started_at", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True)),
        ("completed_at", sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True)),
        ("ai_adjusted", sa.Column("ai_adjusted", sa.Boolean(), server_default=sa.text("false"), nullable=True)),
        ("adjustment_reason", sa.Column("adjustment_reason", sa.String(200), nullable=True)),
        ("original_sets", sa.Column("original_sets", sa.Integer(), nullable=True)),
        ("original_reps", sa.Column("original_reps", sa.Integer(), nullable=True)),
        ("offline_completed", sa.Column("offline_completed", sa.Boolean(), server_default=sa.text("false"), nullable=True)),
        ("offline_sync_id", sa.Column("offline_sync_id", sa.String(100), nullable=True)),
        ("synced_at", sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True)),
    ]

    for column_name, column_def in required_columns:
        if not _column_exists("daily_tasks", column_name):
            op.add_column("daily_tasks", column_def)

    required_indexes = [
        ("ix_daily_tasks_patient_date", ["patient_id", "scheduled_date"]),
        ("ix_daily_tasks_patient_date_status", ["patient_id", "scheduled_date", "status"]),
    ]
    for index_name, index_columns in required_indexes:
        if not _index_exists("daily_tasks", index_name):
            op.create_index(index_name, "daily_tasks", index_columns)


def downgrade() -> None:
    # Guard migration only; avoid destructive downgrade on live data.
    pass

