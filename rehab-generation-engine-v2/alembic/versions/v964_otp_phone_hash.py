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


def _frozen(name):
    """A helper frozen in alembic/frozen (DD-9): never the live application module."""
    import importlib.util
    import sys
    from pathlib import Path

    key = f"alembic_frozen_{name}"
    if key not in sys.modules:
        path = Path(__file__).resolve().parents[1] / "frozen" / f"{name}.py"
        spec = importlib.util.spec_from_file_location(key, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


revision = "v964_otp_phone_hash"
down_revision = "v963_encrypt_pending_registrations"
branch_labels = None
depends_on = None


def _hash_existing_rows(bind) -> None:
    _frozen_module = _frozen("encryption_20261005")
    hash_field = _frozen_module.hash_field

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
