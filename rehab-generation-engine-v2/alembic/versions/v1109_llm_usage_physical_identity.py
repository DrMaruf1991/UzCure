"""Idempotent canonical usage linkage to actual physical dispatch rows."""
from alembic import op
import sqlalchemy as sa

revision = "v1109_usage_physical_identity"
down_revision = "v1108_generation_receipts"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("llm_usage_logs", sa.Column("physical_call_id", sa.BigInteger(), nullable=True))
    op.create_index("uq_llm_usage_physical_call", "llm_usage_logs", ["physical_call_id"], unique=True)


def downgrade():
    op.drop_index("uq_llm_usage_physical_call", table_name="llm_usage_logs")
    op.drop_column("llm_usage_logs", "physical_call_id")
