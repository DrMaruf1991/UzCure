"""Encrypted, revision-bound previews and confirmed exercise media."""

from alembic import op
import sqlalchemy as sa

revision = "v1107_confirmed_plan_media"
down_revision = "v1106_plan_content_text"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "plan_generation_media",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "job_id",
            sa.String(36),
            sa.ForeignKey("plan_generation_jobs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("clinic_id", sa.Integer(), nullable=False),
        sa.Column("doctor_id", sa.Integer(), nullable=False),
        sa.Column("patient_id", sa.Integer(), nullable=False),
        sa.Column("exercise_path", sa.String(100), nullable=False),
        sa.Column("exercise_fingerprint", sa.String(64), nullable=False),
        sa.Column("preview_revision", sa.Integer(), nullable=False),
        sa.Column("confirmed_revision", sa.Integer()),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("source_url_sha", sa.String(64), nullable=False),
        sa.Column("preview_token", sa.Text(), nullable=False),
        sa.Column("content_type", sa.String(40), nullable=False),
        sa.Column("content_sha256", sa.String(64), nullable=False),
        sa.Column("content_size", sa.Integer(), nullable=False),
        sa.Column("content_base64", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("previewed_at", sa.DateTime(timezone=True)),
        sa.Column("confirmed_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_plan_media_scope",
        "plan_generation_media",
        ["clinic_id", "doctor_id", "job_id", "preview_revision"],
    )


def downgrade():
    op.drop_index("ix_plan_media_scope", table_name="plan_generation_media")
    op.drop_table("plan_generation_media")
