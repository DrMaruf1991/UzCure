"""Durable refresh acknowledgements shared by browser tabs and API workers.

Nullable and additive: existing sessions and the previous application image
continue to work during a rolling deployment. No bearer tokens are stored.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "v1114_refresh_retry_receipt"
down_revision = "v1113_doctor_mobile_oncall_and_lab_release"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "user_sessions",
        sa.Column("refresh_retry_receipt", postgresql.JSONB(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("user_sessions", "refresh_retry_receipt")
