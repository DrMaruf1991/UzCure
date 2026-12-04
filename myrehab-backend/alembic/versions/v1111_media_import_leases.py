"""Reserve bounded media ingestion capacity before external download."""
from alembic import op
import sqlalchemy as sa

revision = "v1111_media_import_leases"
down_revision = "v1110_medication_schedule_source"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("plan_media_imports",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("job_id", sa.String(36), sa.ForeignKey("plan_generation_jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("clinic_id", sa.Integer(), nullable=False),
        sa.Column("doctor_id", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_plan_media_import_scope", "plan_media_imports", ["doctor_id", "job_id", "expires_at"])


def downgrade():
    op.drop_index("ix_plan_media_import_scope", table_name="plan_media_imports")
    op.drop_table("plan_media_imports")
