"""v826: SMS security hardening - nullable message + 7-day retention policy.

Revision ID: v826_sms_security_hardening
Revises: v825_missing_tables_and_columns
Create Date: 2026-04-02 07:48:00
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = "v826_sms_security_hardening"
down_revision = "v825_missing_tables_and_columns"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """
    SECURITY: Make sms_jobs.message nullable to support template-based approach.
    
    Instead of storing sensitive OTP codes/passwords in plaintext:
      OLD: message="Tasdiqlash kodi: 123456"
      NEW: template_name="register_otp", template_params='{"otp":"123456"}', message=NULL
    
    Message expansion happens in-memory at send time only.
    template_params cleared immediately after successful send.
    Retention policy: SMS jobs auto-deleted after 7 days (see cleanup cron).
    """
    bind = op.get_bind()
    inspector = inspect(bind)
    
    # Check if sms_jobs table exists
    if "sms_jobs" not in inspector.get_table_names():
        print("[SKIP] sms_jobs table does not exist, skipping")
        return
    
    # Make message column nullable
    with op.batch_alter_table("sms_jobs", schema=None) as batch_op:
        batch_op.alter_column(
            "message",
            existing_type=sa.Text(),
            nullable=True,  # Changed from False to True
        )
        # Add template_params for secure parameter passing
        batch_op.add_column(
            sa.Column("template_params", sa.Text(), nullable=True)
        )
    
    print("[OK] sms_jobs.message is now nullable (template-based security)")
    print("[OK] sms_jobs.template_params added (cleared after send)")
    print("  Retention: 7 days (cleanup via background_scheduler)")


def downgrade() -> None:
    """Revert changes."""
    bind = op.get_bind()
    inspector = inspect(bind)
    
    if "sms_jobs" not in inspector.get_table_names():
        print("[SKIP] sms_jobs table does not exist, skipping")
        return
    
    # Note: This will fail if there are NULL messages in the table
    # Clean up or set default before downgrade
    with op.batch_alter_table("sms_jobs", schema=None) as batch_op:
        batch_op.drop_column("template_params")
        batch_op.alter_column(
            "message",
            existing_type=sa.Text(),
            nullable=False,
        )
    
    print("[OK] Reverted sms_jobs schema changes")
