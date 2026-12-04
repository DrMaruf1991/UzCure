"""ensure otp_codes table exists and code column is VARCHAR(64)

Revision ID: 3836af455cd2
Revises: v839_edu_registry_array_guard
Create Date: 2026-04-20

Fixes:
- OTP service 503 error caused by DB store failure
- Two possible root causes handled safely (idempotent):
  1. otp_codes table does not exist (migration never applied)
  2. otp_codes.code column is VARCHAR(6) instead of VARCHAR(64)
     (db3fb3000b46 migration was not applied — SHA256 hash doesn't fit)
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy import text

revision: str = "3836af455cd2"
down_revision: Union[str, None] = "v839_edu_registry_array_guard"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(conn, table_name: str) -> bool:
    result = conn.execute(
        text(
            "SELECT EXISTS (SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_name = :t)"
        ),
        {"t": table_name},
    )
    return result.scalar()


def _get_column_length(conn, table_name: str, column_name: str):
    result = conn.execute(
        text(
            "SELECT character_maximum_length FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :t AND column_name = :c"
        ),
        {"t": table_name, "c": column_name},
    )
    row = result.fetchone()
    return row[0] if row else None


def upgrade() -> None:
    conn = op.get_bind()

    if not _has_table(conn, "otp_codes"):
        # Table missing entirely — create it
        op.create_table(
            "otp_codes",
            sa.Column("id", sa.String(), nullable=False),
            sa.Column("phone", sa.String(length=20), nullable=False),
            sa.Column("code", sa.String(length=64), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("used", sa.Boolean(), nullable=False, server_default="false"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            op.f("ix_otp_codes_phone"), "otp_codes", ["phone"], unique=False
        )
    else:
        # Table exists — ensure code column is wide enough for SHA256 (64 chars)
        current_length = _get_column_length(conn, "otp_codes", "code")
        if current_length is not None and current_length < 64:
            op.execute("ALTER TABLE otp_codes ALTER COLUMN code TYPE VARCHAR(64)")


def downgrade() -> None:
    # No destructive downgrade — we don't shrink the column or drop the table
    pass
