"""v810: Add missing rehab_plans columns (26 columns total)

These columns were defined in the RehabPlan SQLAlchemy model but were
never created by migrations, causing ProgrammingError when querying.

This migration adds all missing columns idempotently.

Revision ID: v810_missing_plan_cols
Revises: v809_dash_perf_idx
Create Date: 2026-03-24
"""

import sqlalchemy as sa
from alembic import op

revision = "v810_missing_plan_cols"
down_revision = "v809_dash_perf_idx"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)

    # Check which columns exist in rehab_plans table
    existing_columns = {c["name"] for c in inspector.get_columns("rehab_plans")}

    # Add missing pipeline metadata columns
    if "risk_level" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("risk_level", sa.String(30), nullable=True))

    if "supervision_level" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("supervision_level", sa.String(30), nullable=True))

    if "render_mode" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("render_mode", sa.String(30), nullable=True))

    if "engine_version" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("engine_version", sa.String(20), nullable=True))

    if "plan_hash" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("plan_hash", sa.String(64), nullable=True))

    if "prompt_hash" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("prompt_hash", sa.String(64), nullable=True))

    # Add missing timestamp columns
    if "validated_at" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("validated_at", sa.DateTime(timezone=True), nullable=True))

    if "delivered_at" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True))

    # Add START DATE MANAGEMENT columns
    if "planned_start_date" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("planned_start_date", sa.DateTime(timezone=True), nullable=True))

    if "actual_start_date" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("actual_start_date", sa.DateTime(timezone=True), nullable=True))

    if "earliest_start_days" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("earliest_start_days", sa.Integer(), server_default="0"))

    if "latest_start_days" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("latest_start_days", sa.Integer(), server_default="14"))

    if "patient_can_self_delay" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("patient_can_self_delay", sa.Boolean(), server_default="true"))

    if "delay_approval_threshold_days" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("delay_approval_threshold_days", sa.Integer(), server_default="7"))

    if "auto_alert_sent" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("auto_alert_sent", sa.Boolean(), server_default="false"))

    # Add DELAY TRACKING columns
    if "delay_reason" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("delay_reason", sa.String(50), nullable=True))

    if "delay_notes" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("delay_notes", sa.Text(), nullable=True))

    if "delay_count" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("delay_count", sa.Integer(), server_default="0"))

    # Add RAMP-UP START columns
    if "ramp_up_enabled" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("ramp_up_enabled", sa.Boolean(), server_default="false"))

    if "ramp_up_days" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("ramp_up_days", sa.Integer(), server_default="3"))

    # Add PAUSE & RESUME columns
    if "is_paused" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("is_paused", sa.Boolean(), server_default="false"))

    if "paused_at" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True))

    if "pause_reason" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("pause_reason", sa.String(50), nullable=True))

    if "pause_notes" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("pause_notes", sa.Text(), nullable=True))

    if "pause_count" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("pause_count", sa.Integer(), server_default="0"))

    if "total_pause_days" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("total_pause_days", sa.Integer(), server_default="0"))

    if "max_pause_days" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("max_pause_days", sa.Integer(), server_default="3"))

    # Add READINESS CHECK columns
    if "readiness_check_completed" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("readiness_check_completed", sa.Boolean(), server_default="false"))

    if "readiness_check_passed" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("readiness_check_passed", sa.Boolean(), nullable=True))

    if "readiness_check_data" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("readiness_check_data", sa.JSON(), nullable=True))

    if "readiness_check_at" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("readiness_check_at", sa.DateTime(timezone=True), nullable=True))

    # Add SCHEDULE SHIFT TRACKING columns
    if "original_start_date" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("original_start_date", sa.DateTime(timezone=True), nullable=True))

    if "schedule_shift_days" not in existing_columns:
        op.add_column("rehab_plans", sa.Column("schedule_shift_days", sa.Integer(), server_default="0"))


def downgrade() -> None:
    # Drop all columns in reverse order
    op.drop_column("rehab_plans", "schedule_shift_days")
    op.drop_column("rehab_plans", "original_start_date")
    op.drop_column("rehab_plans", "readiness_check_at")
    op.drop_column("rehab_plans", "readiness_check_data")
    op.drop_column("rehab_plans", "readiness_check_passed")
    op.drop_column("rehab_plans", "readiness_check_completed")
    op.drop_column("rehab_plans", "max_pause_days")
    op.drop_column("rehab_plans", "total_pause_days")
    op.drop_column("rehab_plans", "pause_count")
    op.drop_column("rehab_plans", "pause_notes")
    op.drop_column("rehab_plans", "pause_reason")
    op.drop_column("rehab_plans", "paused_at")
    op.drop_column("rehab_plans", "is_paused")
    op.drop_column("rehab_plans", "ramp_up_days")
    op.drop_column("rehab_plans", "ramp_up_enabled")
    op.drop_column("rehab_plans", "delay_count")
    op.drop_column("rehab_plans", "delay_notes")
    op.drop_column("rehab_plans", "delay_reason")
    op.drop_column("rehab_plans", "auto_alert_sent")
    op.drop_column("rehab_plans", "delay_approval_threshold_days")
    op.drop_column("rehab_plans", "patient_can_self_delay")
    op.drop_column("rehab_plans", "latest_start_days")
    op.drop_column("rehab_plans", "earliest_start_days")
    op.drop_column("rehab_plans", "actual_start_date")
    op.drop_column("rehab_plans", "planned_start_date")
    op.drop_column("rehab_plans", "delivered_at")
    op.drop_column("rehab_plans", "validated_at")
    op.drop_column("rehab_plans", "prompt_hash")
    op.drop_column("rehab_plans", "plan_hash")
    op.drop_column("rehab_plans", "engine_version")
    op.drop_column("rehab_plans", "render_mode")
    op.drop_column("rehab_plans", "supervision_level")
    op.drop_column("rehab_plans", "risk_level")
