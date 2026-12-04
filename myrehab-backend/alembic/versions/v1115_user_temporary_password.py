"""v1115 — one-time temporary password state on users.

`must_change_password` gates every non-auth endpoint until the user picks a
password; `temp_password_expires_at` bounds an administrator-issued first-login
credential to 72 hours.
"""
from alembic import op
import sqlalchemy as sa

revision = "v1115_user_temporary_password"
down_revision = "v1114_refresh_retry_receipt"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("must_change_password", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column("users", sa.Column("temp_password_expires_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "temp_password_expires_at")
    op.drop_column("users", "must_change_password")
