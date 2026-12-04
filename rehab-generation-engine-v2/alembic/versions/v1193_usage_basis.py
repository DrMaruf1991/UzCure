"""Retain whether usage was provider-reported, reserved, or historically unknown."""
from alembic import op
import sqlalchemy as sa

revision = "v1193_usage_basis"
down_revision = "v1192_patient_education_reviews"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("llm_usage_logs", sa.Column("usage_basis", sa.String(24), nullable=True))
    op.create_check_constraint("ck_llm_usage_basis", "llm_usage_logs", "usage_basis IS NULL OR usage_basis IN ('provider_reported', 'reserved_estimate', 'unknown')")


def downgrade():
    connection = op.get_bind()
    connection.execute(sa.text("LOCK TABLE llm_usage_logs IN ACCESS EXCLUSIVE MODE"))
    if connection.execute(sa.text("SELECT EXISTS(SELECT 1 FROM llm_usage_logs WHERE usage_basis IS NOT NULL)")).scalar():
        raise RuntimeError("Usage provenance history must be preserved; downgrade refused")
    op.drop_constraint("ck_llm_usage_basis", "llm_usage_logs", type_="check")
    op.drop_column("llm_usage_logs", "usage_basis")
