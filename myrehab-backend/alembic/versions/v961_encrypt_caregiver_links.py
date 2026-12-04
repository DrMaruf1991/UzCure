"""v961: encrypt caregiver_links name/phone and drop email.

caregiver_links currently stores caregiver_name (NOT NULL), caregiver_phone,
and caregiver_email as plain VARCHAR. The project has standardized on no
user email and on at-rest encryption for any identity PHI.

This migration:
  1. Expands caregiver_name and caregiver_phone to VARCHAR(512) so Fernet
     ciphertext fits.
  2. Re-writes existing rows through the application Fernet encryptor so
     they are stored as ciphertext.
  3. Drops caregiver_email.

The application model switches caregiver_name / caregiver_phone to
EncryptedString in the same change set. After this migration the column
type stays VARCHAR but the values are ciphertext that SQLAlchemy's
TypeDecorator transparently decrypts on load.

Idempotent: the encrypt step skips rows whose value already looks like
Fernet output (starts with ``gAAAA``).

Revision ID: v961_encrypt_caregiver_links
Revises: v960_drop_patient_pii_columns
Create Date: 2026-05-16
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "v961_encrypt_caregiver_links"
down_revision = "v960_drop_patient_pii_columns"
branch_labels = None
depends_on = None


def _encrypt_existing_rows(bind) -> None:
    from app.core.encryption import get_encryptor

    enc = get_encryptor()
    rows = bind.execute(sa.text(
        "SELECT id, caregiver_name, caregiver_phone FROM caregiver_links"
    )).fetchall()

    for row in rows:
        new_name = row.caregiver_name
        if new_name and not new_name.startswith("gAAAA"):
            new_name = enc.encrypt(new_name)

        new_phone = row.caregiver_phone
        if new_phone and not new_phone.startswith("gAAAA"):
            new_phone = enc.encrypt(new_phone)

        if new_name != row.caregiver_name or new_phone != row.caregiver_phone:
            bind.execute(
                sa.text(
                    "UPDATE caregiver_links SET caregiver_name = :n, caregiver_phone = :p WHERE id = :id"
                ),
                {"n": new_name, "p": new_phone, "id": row.id},
            )


def upgrade() -> None:
    op.alter_column(
        "caregiver_links", "caregiver_name",
        existing_type=sa.String(length=100),
        type_=sa.String(length=512),
        existing_nullable=False,
    )
    op.alter_column(
        "caregiver_links", "caregiver_phone",
        existing_type=sa.String(length=20),
        type_=sa.String(length=512),
        existing_nullable=True,
    )

    _encrypt_existing_rows(op.get_bind())

    op.drop_column("caregiver_links", "caregiver_email")


def downgrade() -> None:
    op.add_column(
        "caregiver_links",
        sa.Column("caregiver_email", sa.String(length=255), nullable=True),
    )
    op.alter_column(
        "caregiver_links", "caregiver_phone",
        existing_type=sa.String(length=512),
        type_=sa.String(length=20),
        existing_nullable=True,
    )
    op.alter_column(
        "caregiver_links", "caregiver_name",
        existing_type=sa.String(length=512),
        type_=sa.String(length=100),
        existing_nullable=False,
    )
