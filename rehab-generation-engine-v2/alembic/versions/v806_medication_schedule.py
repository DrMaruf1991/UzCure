"""v806 - Medication schedule table for timed drug reminders

Creates medication_schedules table.
Doctor sets medication times during plan review.
Patient sees schedule on dashboard + gets push reminders.

Revision ID: v806_medication_schedule
Revises: v805_eb_notification_system
Create Date: 2026-03-22
"""
from alembic import op
import sqlalchemy as sa

revision = "v806_medication_schedule"
down_revision = "v805_eb_notification_system"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "medication_schedules",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("plan_id", sa.Integer(), sa.ForeignKey("rehab_plans.id", ondelete="SET NULL"), nullable=True, index=True),
        sa.Column("drug_name", sa.String(200), nullable=False),
        sa.Column("dose", sa.String(100), nullable=True),
        sa.Column("route", sa.String(50), nullable=True),
        sa.Column("drug_class", sa.String(100), nullable=True),
        sa.Column("time_slot", sa.String(20), nullable=False),
        sa.Column("scheduled_time", sa.Time(), nullable=False),
        sa.Column("label", sa.String(100), nullable=True),
        sa.Column("instructions_en", sa.Text(), nullable=True),
        sa.Column("instructions_ru", sa.Text(), nullable=True),
        sa.Column("instructions_uz", sa.Text(), nullable=True),
        sa.Column("exercise_gap_minutes", sa.Integer(), nullable=True),
        sa.Column("exercise_gap_reason", sa.String(200), nullable=True),
        sa.Column("is_active", sa.Boolean(), default=True),
        sa.Column("notify_patient", sa.Boolean(), default=True),
        sa.Column("notify_caregiver", sa.Boolean(), default=False),
        sa.Column("set_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now()),
    )
    op.create_index("ix_med_schedule_patient_active", "medication_schedules", ["patient_id", "is_active"])


def downgrade():
    op.drop_table("medication_schedules")
