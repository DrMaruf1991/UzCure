"""v824: Add sms_jobs outbox table for reliable async SMS delivery.

Revision ID: v824_sms_jobs_outbox
Revises: v823_initiated_by_field
Create Date: 2026-04-01 12:55:00
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = "v824_sms_jobs_outbox"
down_revision = "v823_initiated_by_field"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = inspector.get_table_names()

    if "sms_jobs" not in tables:
        op.create_table(
            "sms_jobs",
            sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
            sa.Column("phone", sa.String(length=20), nullable=False),
            sa.Column("message", sa.Text(), nullable=False),
            sa.Column("template_name", sa.String(length=100), nullable=True),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="queued"),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="5"),
            sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("provider_request_id", sa.String(length=100), nullable=True),
            sa.Column("provider_response", sa.Text(), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("dedupe_key", sa.String(length=200), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        )
        op.create_index("ix_sms_jobs_phone", "sms_jobs", ["phone"], unique=False)
        op.create_index("ix_sms_jobs_status", "sms_jobs", ["status"], unique=False)
        op.create_index("ix_sms_jobs_status_next_retry", "sms_jobs", ["status", "next_retry_at"], unique=False)
        op.create_index("ix_sms_jobs_dedupe_key", "sms_jobs", ["dedupe_key"], unique=True)
        print("[OK] Created sms_jobs outbox table")
    else:
        print("[SKIP] sms_jobs table already exists")


def downgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = inspector.get_table_names()

    if "sms_jobs" in tables:
        op.drop_index("ix_sms_jobs_dedupe_key", table_name="sms_jobs")
        op.drop_index("ix_sms_jobs_status_next_retry", table_name="sms_jobs")
        op.drop_index("ix_sms_jobs_status", table_name="sms_jobs")
        op.drop_index("ix_sms_jobs_phone", table_name="sms_jobs")
        op.drop_table("sms_jobs")
        print("[OK] Dropped sms_jobs outbox table")
