"""v964: replace otp_codes.phone with phone_hash.

OTP rows are ephemeral (5-minute TTL) and the phone is never read back —
only matched for lookup. Storing it as plaintext leaks PHI into backup
windows and log dumps. This migration replaces the phone column with a
SHA-256 phone_hash and drops the original column.

Existing rows are hashed in place. The new index sits on phone_hash.

Revision ID: v964_otp_phone_hash
Revises: v963_encrypt_pending_registrations
Create Date: 2026-05-16
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "v964_otp_phone_hash"
down_revision = "v963_encrypt_pending_registrations"
branch_labels = None
depends_on = None


def _hash_existing_rows(bind) -> None:
    from app.core.encryption import hash_field

    rows = bind.execute(sa.text("SELECT id, phone FROM otp_codes")).fetchall()
    for row in rows:
        h = hash_field(row.phone) if row.phone else None
        bind.execute(
            sa.text("UPDATE otp_codes SET phone_hash = :h WHERE id = :id"),
            {"h": h, "id": row.id},
        )


def upgrade() -> None:
    op.add_column(
        "otp_codes",
        sa.Column("phone_hash", sa.String(length=64), nullable=True),
    )

    _hash_existing_rows(op.get_bind())

    op.drop_index("ix_otp_codes_phone", table_name="otp_codes")
    op.drop_column("otp_codes", "phone")
    op.create_index("ix_otp_codes_phone_hash", "otp_codes", ["phone_hash"])


def downgrade() -> None:
    op.drop_index("ix_otp_codes_phone_hash", table_name="otp_codes")
    op.add_column(
        "otp_codes",
        sa.Column("phone", sa.String(length=20), nullable=True),
    )
    op.create_index("ix_otp_codes_phone", "otp_codes", ["phone"])
    op.drop_column("otp_codes", "phone_hash")
