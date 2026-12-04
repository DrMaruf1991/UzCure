"""Idempotent paid-call reservation identity; preserve historical ledger rows."""
from alembic import op
import sqlalchemy as sa

revision = "v1148_paid_call_reservation_identity"
down_revision = "v1147_registry_media_content_review"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("plan_generation_calls", sa.Column("reservation_token", sa.String(32), nullable=True))
    op.create_index("uq_plan_calls_reservation_token", "plan_generation_calls", ["reservation_token"], unique=True)


def downgrade():
    op.drop_index("uq_plan_calls_reservation_token", table_name="plan_generation_calls")
    op.drop_column("plan_generation_calls", "reservation_token")
