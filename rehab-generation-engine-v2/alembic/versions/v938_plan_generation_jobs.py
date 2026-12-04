"""v938: plan_generation_jobs + ai_suggested_exercises tables.

Plan v2 (single-call structured-output rewrite) replaces the long-lived SSE stream
with a job-queue pattern. Doctors POST a generation request, get a job_id back
instantly, then poll a status endpoint while a background worker runs the LLM
call. AI-suggested exercises invented by the LLM (when no registry match exists)
are queued in a separate review table for clinic admins.

Revision ID: v938_plan_generation_jobs
Revises: v937_drug_safety_i18n_columns
Create Date: 2026-05-05
"""
import sqlalchemy as sa
from alembic import op


revision = "v938_plan_generation_jobs"
down_revision = "v937_drug_safety_i18n_columns"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "plan_generation_jobs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("doctor_id", sa.Integer(), nullable=False, index=True),
        sa.Column("clinic_id", sa.Integer(), nullable=False, index=True),
        sa.Column("patient_id", sa.Integer(), nullable=True, index=True),
        sa.Column("request_payload", sa.JSON(), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False, index=True),
        sa.Column(
            "status",
            sa.String(length=20),
            nullable=False,
            server_default="queued",
            index=True,
        ),
        sa.Column("progress_step", sa.String(length=80), nullable=True),
        sa.Column("result_json", sa.JSON(), nullable=True),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("verdict", sa.String(length=40), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("cache_read_tokens", sa.Integer(), nullable=True),
        sa.Column("estimated_cost_usd", sa.Numeric(10, 4), nullable=True),
        sa.Column("model", sa.String(length=80), nullable=True),
        sa.Column("ai_suggested_exercise_count", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_plan_jobs_doctor_status",
        "plan_generation_jobs",
        ["doctor_id", "status"],
    )

    op.create_table(
        "ai_suggested_exercises",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("condition", sa.String(length=300), nullable=True),
        sa.Column("doctor_id", sa.Integer(), nullable=False, index=True),
        sa.Column("clinic_id", sa.Integer(), nullable=False, index=True),
        sa.Column("plan_job_id", sa.String(length=36), nullable=False, index=True),
        sa.Column(
            "status",
            sa.String(length=20),
            nullable=False,
            server_default="pending_review",
            index=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by", sa.Integer(), nullable=True),
        sa.Column("admin_note", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("ai_suggested_exercises")
    op.drop_index("ix_plan_jobs_doctor_status", table_name="plan_generation_jobs")
    op.drop_table("plan_generation_jobs")
