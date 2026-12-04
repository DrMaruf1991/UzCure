"""v1053: encrypt nurse_visits PHI at rest.

`nurse_visits` stored a patient's NAME, HOME ADDRESS, GPS COORDINATES, clinical
NOTES and VITALS in plaintext, while 55 columns elsewhere in this codebase are
Fernet-encrypted (`patients.diagnosis`, `users.encrypted_full_name`,
`patient_allergies.allergen`). Nothing reported the inconsistency — it was found
by reading model files, which is why `/health.phi_at_rest` now audits the whole
class on every request.

THE COLUMN TYPES MUST CHANGE OR WRITES BREAK. Ciphertext cannot be stored in
`DOUBLE PRECISION`, and a Fernet token is longer than the plaintext it replaces:

    patient_name      VARCHAR(255)      -> VARCHAR(512)   (token is longer)
    latitude          DOUBLE PRECISION  -> VARCHAR(255)   (EncryptedFloat)
    longitude         DOUBLE PRECISION  -> VARCHAR(255)
    nurse_latitude    DOUBLE PRECISION  -> VARCHAR(255)
    nurse_longitude   DOUBLE PRECISION  -> VARCHAR(255)
    vitals            JSON              -> BYTEA          (EncryptedJSON)
    patient_address / notes stay TEXT.

SAFE BECAUSE THE TABLE IS EMPTY. Verified against production 2026-07-28:
`SELECT count(*) FROM nurse_visits` = 0, so there is no plaintext to convert and
no risk of a partial re-encryption. A non-empty table would need the
read-decrypt-write pass that v1004_encrypt_clinical_phi_inplace performs; this
migration REFUSES to run in that case rather than silently corrupting rows.

Encrypting the coordinates is safe because they are never compared numerically
anywhere in the codebase — checked before the change. Ciphertext destroys
ordering, range scans and indexes, silently.

Revision ID: v1053_encrypt_nurse_visit_phi
Revises: v1052_assignment_guard_stats
"""

import sqlalchemy as sa
from alembic import op

revision = "v1053_encrypt_nurse_visit_phi"
down_revision = "v1052_assignment_guard_stats"
branch_labels = None
depends_on = None

TABLE = "nurse_visits"


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if TABLE not in inspector.get_table_names():
        return

    existing = {c["name"]: c for c in inspector.get_columns(TABLE)}

    # REFUSE rather than corrupt. Converting a populated table needs a
    # decrypt/encrypt pass, not an ALTER; failing loudly is the safe default.
    rows = bind.execute(sa.text(f"SELECT count(*) FROM {TABLE}")).scalar() or 0
    already_encrypted = str(existing.get("vitals", {}).get("type", "")).upper().startswith("BYTEA")
    if rows and not already_encrypted:
        raise RuntimeError(
            f"{TABLE} holds {rows} plaintext rows. This migration only handles an "
            "EMPTY table; a populated one needs the read-decrypt-write pass used "
            "by v1004_encrypt_clinical_phi_inplace. Refusing to ALTER and corrupt."
        )

    if "patient_name" in existing:
        op.alter_column(TABLE, "patient_name", type_=sa.String(512), existing_nullable=False)
    for col in ("latitude", "longitude", "nurse_latitude", "nurse_longitude"):
        if col in existing:
            op.execute(
                f'ALTER TABLE {TABLE} ALTER COLUMN "{col}" TYPE VARCHAR(255) USING "{col}"::text'
            )
    if "vitals" in existing:
        op.execute(f'ALTER TABLE {TABLE} ALTER COLUMN "vitals" TYPE BYTEA USING NULL')


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if TABLE not in inspector.get_table_names():
        return
    existing = {c["name"] for c in inspector.get_columns(TABLE)}
    for col in ("latitude", "longitude", "nurse_latitude", "nurse_longitude"):
        if col in existing:
            op.execute(f'ALTER TABLE {TABLE} ALTER COLUMN "{col}" TYPE DOUBLE PRECISION USING NULL')
    if "vitals" in existing:
        op.execute(f'ALTER TABLE {TABLE} ALTER COLUMN "vitals" TYPE JSON USING NULL')
    if "patient_name" in existing:
        op.alter_column(TABLE, "patient_name", type_=sa.String(255), existing_nullable=False)
