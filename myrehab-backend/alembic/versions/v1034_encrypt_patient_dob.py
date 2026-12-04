"""v1034: encrypt patient.date_of_birth at rest (EncryptedDate).

date_of_birth was a plaintext ``TIMESTAMP`` — a HIPAA identifier stored in the
clear while the other patient identifiers (name, phone, diagnosis) were already
Fernet-encrypted. The model column is now ``EncryptedDate``, which stores an
encrypted ISO ``YYYY-MM-DD`` string and returns a ``datetime.date`` on read.

This migration switches the physical column type ``TIMESTAMP -> VARCHAR(255)`` so
it can hold the Fernet ciphertext. The column was verified EMPTY in production at
authoring time (23 patients, 0 non-null DOB), so the ``::text`` cast of any
residual value is a safe no-op and there is no plaintext to re-encrypt. Runs
before the app serves (start.sh: alembic upgrade heads → uvicorn), so the new
model never reads the old type.

Postgres-only (SQLite test DBs build the schema from the model via create_all).

Revision ID: v1034_encrypt_patient_dob
Revises: v1033_plan_job_inflight_idempotency
Create Date: 2026-07-17
"""

from __future__ import annotations

from alembic import op

revision = "v1034_encrypt_patient_dob"
down_revision = "v1033_plan_job_inflight_idempotency"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(
        "ALTER TABLE patients "
        "ALTER COLUMN date_of_birth TYPE VARCHAR(255) "
        "USING date_of_birth::text"
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    # Encrypted strings cannot cast back to TIMESTAMP; revert the type and null
    # the (re-encryptable) values. Downgrade is an emergency path only.
    op.execute(
        "ALTER TABLE patients "
        "ALTER COLUMN date_of_birth TYPE TIMESTAMP "
        "USING NULL"
    )
