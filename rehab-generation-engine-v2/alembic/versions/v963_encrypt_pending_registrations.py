"""v963: encrypt pending_registrations PHI; add phone_hash for search.

pending_registrations stores the OTP-flow staging row (phone, full_name)
prior to verification. Both fields are PHI and were stored as plain
VARCHAR. This migration:

  1. ADDs phone_hash VARCHAR(64) for hash-based lookup.
  2. Encrypts existing rows in place and populates phone_hash from the
     original plaintext.
  3. Expands phone (20 → 512) and full_name (100 → 512) to fit ciphertext.
  4. Swaps the index from phone to phone_hash.

Idempotent: rows whose value already looks like Fernet ciphertext
(``gAAAA...``) are skipped.

Revision ID: v963_encrypt_pending_registrations
Revises: v962_encrypt_invite_token_pii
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


revision = "v963_encrypt_pending_registrations"
down_revision = "v962_encrypt_invite_token_pii"
branch_labels = None
depends_on = None


def _encrypt_and_hash_rows(bind) -> None:
    _frozen_module = _frozen("encryption_20261005")
    get_encryptor = _frozen_module.get_encryptor
    hash_field = _frozen_module.hash_field

    enc = get_encryptor()
    rows = bind.execute(sa.text(
        "SELECT id, phone, full_name, phone_hash FROM pending_registrations"
    )).fetchall()

    for row in rows:
        if row.phone and row.phone.startswith("gAAAA"):
            plaintext_phone = enc.decrypt(row.phone)
            new_phone = row.phone
        else:
            plaintext_phone = row.phone
            new_phone = enc.encrypt(row.phone) if row.phone else None

        if row.full_name and row.full_name.startswith("gAAAA"):
            new_full_name = row.full_name
        else:
            new_full_name = enc.encrypt(row.full_name) if row.full_name else None

        new_phone_hash = row.phone_hash or (hash_field(plaintext_phone) if plaintext_phone else None)

        bind.execute(
            sa.text(
                "UPDATE pending_registrations "
                "SET phone = :p, full_name = :n, phone_hash = :h "
                "WHERE id = :id"
            ),
            {"p": new_phone, "n": new_full_name, "h": new_phone_hash, "id": row.id},
        )


def upgrade() -> None:
    op.add_column(
        "pending_registrations",
        sa.Column("phone_hash", sa.String(length=64), nullable=True),
    )

    op.alter_column(
        "pending_registrations", "phone",
        existing_type=sa.String(length=20),
        type_=sa.String(length=512),
        existing_nullable=False,
    )
    op.alter_column(
        "pending_registrations", "full_name",
        existing_type=sa.String(length=100),
        type_=sa.String(length=512),
        existing_nullable=False,
    )

    _encrypt_and_hash_rows(op.get_bind())

    op.drop_index("ix_pending_registrations_phone", table_name="pending_registrations")
    op.create_index(
        "ix_pending_registrations_phone_hash",
        "pending_registrations",
        ["phone_hash"],
    )


def _decrypt_rows(bind) -> None:
    _frozen_module = _frozen("encryption_20261005")
    get_encryptor = _frozen_module.get_encryptor

    enc = get_encryptor()
    rows = bind.execute(sa.text(
        "SELECT id, phone, full_name FROM pending_registrations"
    )).fetchall()
    for row in rows:
        new_phone = row.phone
        if new_phone and new_phone.startswith("gAAAA"):
            new_phone = enc.decrypt(new_phone)
        new_full_name = row.full_name
        if new_full_name and new_full_name.startswith("gAAAA"):
            new_full_name = enc.decrypt(new_full_name)
        bind.execute(
            sa.text(
                "UPDATE pending_registrations SET phone = :p, full_name = :n WHERE id = :id"
            ),
            {"p": new_phone, "n": new_full_name, "id": row.id},
        )


def downgrade() -> None:
    _decrypt_rows(op.get_bind())

    op.drop_index("ix_pending_registrations_phone_hash", table_name="pending_registrations")
    op.create_index(
        "ix_pending_registrations_phone",
        "pending_registrations",
        ["phone"],
    )

    op.alter_column(
        "pending_registrations", "full_name",
        existing_type=sa.String(length=512),
        type_=sa.String(length=100),
        existing_nullable=False,
    )
    op.alter_column(
        "pending_registrations", "phone",
        existing_type=sa.String(length=512),
        type_=sa.String(length=20),
        existing_nullable=False,
    )

    op.drop_column("pending_registrations", "phone_hash")
