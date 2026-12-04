"""Persist each explicit generation submission intent and its job alias."""
from alembic import op
import sqlalchemy as sa

revision = "v1108_generation_receipts"
down_revision = "v1107_confirmed_plan_media"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "plan_generation_request_receipts",
        sa.Column("clinic_id", sa.Integer(), primary_key=True),
        sa.Column("doctor_id", sa.Integer(), primary_key=True),
        sa.Column("key_sha256", sa.String(64), primary_key=True),
        sa.Column("patient_id", sa.Integer(), nullable=False),
        sa.Column("client_request_hash", sa.String(64), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("job_id", sa.String(36), sa.ForeignKey("plan_generation_jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_plan_generation_request_receipts_job_id", "plan_generation_request_receipts", ["job_id"])


def downgrade():
    op.drop_index("ix_plan_generation_request_receipts_job_id", table_name="plan_generation_request_receipts")
    op.drop_table("plan_generation_request_receipts")
