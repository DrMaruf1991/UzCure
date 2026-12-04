"""Atomic activation receipts and lossless reviewed clinical text."""

from alembic import op
import sqlalchemy as sa

revision = "v1106_plan_content_text"
down_revision = "v1105_candidate_checkpoints"
branch_labels = None
depends_on = None

_TEXT_COLUMNS = {
    "rehab_phases": {"phase_name": 100},
    "plan_exercises": {"exercise_name": 200, "frequency": 50, "video_url": 500,
                       "thumbnail_url": 500, "evidence_source": 500, "evidence_level": 10},
    "daily_tasks": {"exercise_name": 200, "exercise_video_url": 500, "exercise_thumbnail_url": 500},
    "patient_medications": {"drug_name": 512, "medication_name": 512, "dose": 100,
                            "frequency": 100, "intended_indication": 512},
}


def upgrade() -> None:
    for table, columns in _TEXT_COLUMNS.items():
        for column, size in columns.items():
            op.alter_column(table, column, existing_type=sa.String(size), type_=sa.Text())
    op.create_table(
        "plan_activation_receipts",
        sa.Column("job_id", sa.String(36), sa.ForeignKey("plan_generation_jobs.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("plan_id", sa.Integer(), sa.ForeignKey("rehab_plans.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("doctor_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("clinic_id", sa.Integer(), sa.ForeignKey("clinics.id", ondelete="CASCADE"), nullable=False),
        sa.Column("reviewed_edit_count", sa.Integer(), nullable=False),
        sa.Column("activated_edit_count", sa.Integer(), nullable=False),
        sa.Column("request_digest", sa.String(64), nullable=False),
        sa.Column("version_number", sa.Float(), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("output_language", sa.String(10), nullable=False),
    )


def downgrade() -> None:
    # Width reductions would either truncate valid reviewed content or fail
    # after deployment. Keep the compatible TEXT widening on rollback.
    op.drop_table("plan_activation_receipts")
