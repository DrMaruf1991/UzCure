"""v989_otp_attempts — add otp_codes.attempts for DB-path brute-force lockout.

The OTP verify DB path never tracked failed attempts (the in-memory fallback
did), so `OTPService.MAX_ATTEMPTS` was unenforced wherever the DB was reachable
(i.e. production). Add the counter; `verify_otp` increments it on each wrong
code and invalidates the record once it reaches MAX_ATTEMPTS.

Existing rows backfill to 0 via server_default. Not clinic-scoped (otp_codes
is phone-hash keyed, no tenant column).
"""
from alembic import op
import sqlalchemy as sa


revision = "v989_otp_attempts"
down_revision = "v988_notifications_user_created_idx"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "otp_codes",
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("otp_codes", "attempts")
