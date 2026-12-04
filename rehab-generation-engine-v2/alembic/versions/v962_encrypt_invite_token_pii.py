"""v962: encrypt invite_tokens patient_name and patient_phone.

The invite row needs to persist the invited patient's name and phone so
that the doctor can re-send the invite if delivery failed. Storing them
in plaintext is a PHI leak. Switch to Fernet via EncryptedString and
expand the columns to fit ciphertext.

Idempotent: rows whose value already looks like Fernet output
(``gAAAA...``) are skipped.

Revision ID: v962_encrypt_invite_token_pii
Revises: v961_encrypt_caregiver_links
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


revision = "v962_encrypt_invite_token_pii"
down_revision = "v961_encrypt_caregiver_links"
branch_labels = None
depends_on = None


def _encrypt_existing_rows(bind) -> None:
    _frozen_module = _frozen("encryption_20261005")
    get_encryptor = _frozen_module.get_encryptor

    enc = get_encryptor()
    rows = bind.execute(sa.text(
        "SELECT id, patient_name, patient_phone FROM invite_tokens"
    )).fetchall()

    for row in rows:
        new_name = row.patient_name
        if new_name and not new_name.startswith("gAAAA"):
            new_name = enc.encrypt(new_name)

        new_phone = row.patient_phone
        if new_phone and not new_phone.startswith("gAAAA"):
            new_phone = enc.encrypt(new_phone)

        if new_name != row.patient_name or new_phone != row.patient_phone:
            bind.execute(
                sa.text(
                    "UPDATE invite_tokens SET patient_name = :n, patient_phone = :p WHERE id = :id"
                ),
                {"n": new_name, "p": new_phone, "id": row.id},
            )


def upgrade() -> None:
    op.alter_column(
        "invite_tokens", "patient_name",
        existing_type=sa.String(length=255),
        type_=sa.String(length=512),
        existing_nullable=False,
    )
    op.alter_column(
        "invite_tokens", "patient_phone",
        existing_type=sa.String(length=20),
        type_=sa.String(length=512),
        existing_nullable=True,
    )

    _encrypt_existing_rows(op.get_bind())


def downgrade() -> None:
    op.alter_column(
        "invite_tokens", "patient_phone",
        existing_type=sa.String(length=512),
        type_=sa.String(length=20),
        existing_nullable=True,
    )
    op.alter_column(
        "invite_tokens", "patient_name",
        existing_type=sa.String(length=512),
        type_=sa.String(length=255),
        existing_nullable=False,
    )
