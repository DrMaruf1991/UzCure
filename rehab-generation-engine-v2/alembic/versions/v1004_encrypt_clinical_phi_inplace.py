"""v1004: encrypt clinical PHI in-place (medications, allergies, lab notes, consent text).

Supersedes v951's separate-column approach. v951 added empty ``*_encrypted``
LargeBinary columns that the application model layer never adopted, so the
clinical PHI itself stayed in plaintext at rest. This migration instead switches
the affected columns to the application-level Fernet encryption
(``EncryptedString`` / ``EncryptedText``), matching the in-place pattern already
in production for ``patients.diagnosis``, ``users.encrypted_*``, caregiver_links
(v961), invite_tokens (v962), and pending_registrations (v963).

Fields encrypted (free-text / drug-identifying PHI; none queried at SQL level):
  patient_medications     : drug_name, medication_name, drug_generic_name,
                            intended_indication   (VARCHAR(200) -> VARCHAR(512))
                            notes, supporting_guidelines   (TEXT, shape unchanged)
  patient_allergies       : allergen               (VARCHAR(100) -> VARCHAR(512))
  patient_lab_results     : notes                  (TEXT)
  patient_consent_records : consent_text_shown     (TEXT)

NB: drug_name is the *real* drug column; medication_name is a legacy NOT-NULL
mirror auto-synced from drug_name on insert. v951 only targeted medication_name,
which would have left the actual drug identity in drug_name plaintext — both are
encrypted here.

Deliberately NOT encrypted (documented decision, not an oversight):
  - patient_lab_results.value + patient_vital_signs.* : structured numerics used
    in Python safety comparisons (patient_documents.py, patient_vitals.py) and in
    SQL ranges/aggregations. Encrypting numeric -> string would break those paths
    and charting for marginal PHI benefit.
  - patient_lab_results.test_name : queried by equality (patient_labs.py); would
    require a searchable hash companion. Low-identifiability routine test labels.
  - patient_medications.drug_class, *.reported_by : coded class / lab-provider
    identity respectively, not patient PHI.

Idempotent: the encrypt step skips any value already in Fernet form ("gAAAA"
prefix), so a partial/repeated run never double-encrypts. The vestigial v951
``*_encrypted`` columns are dropped if present (verified empty; zero application
references), which also restores model<->migration schema parity because
Base.metadata.create_all (the test schema source) never builds them.

Reversible: downgrade() decrypts ciphertext back to plaintext BEFORE narrowing
the VARCHAR columns — an improvement over v961, whose downgrade would fail on
ciphertext longer than the original column width — then re-creates the v951
columns. All column add/drop/alter steps are guarded by an inspector existence
check so the migration is safe regardless of whether v951 was applied.

WARNING: upgrade() rewrites live PHI rows. Run only against a database with a
verified, restorable backup, and validate on staging first.

Revision ID: v1004_encrypt_clinical_phi_inplace
Revises: v1003_nurse_visit_assigned_user
Create Date: 2026-06-17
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


revision = "v1004_encrypt_clinical_phi_inplace"
down_revision = "v1003_nurse_visit_assigned_user"
branch_labels = None
depends_on = None


# table -> textual PHI columns switched to application-level encryption.
_ENCRYPTED_FIELDS: dict[str, list[str]] = {
    "patient_medications": [
        "drug_name",
        "medication_name",
        "drug_generic_name",
        "intended_indication",
        "notes",
        "supporting_guidelines",
    ],
    "patient_allergies": ["allergen"],
    "patient_lab_results": ["notes"],
    "patient_consent_records": ["consent_text_shown"],
}

# VARCHAR columns that must be widened to hold Fernet ciphertext.
# (512 fits ~255 chars of plaintext; every source field here is <= 200.)
# Tuple: (column, original_length, nullable). TEXT columns need no width change.
_WIDEN_TO_512: dict[str, list[tuple[str, int, bool]]] = {
    "patient_medications": [
        ("drug_name", 200, False),
        ("medication_name", 200, False),
        ("drug_generic_name", 200, True),
        ("intended_indication", 200, True),
    ],
    "patient_allergies": [("allergen", 100, False)],
}

# v951's never-adopted encrypted columns (LargeBinary, empty), dropped here.
_V951_COLUMNS: list[tuple[str, str]] = [
    ("patient_medications", "medication_name_encrypted"),
    ("patient_medications", "notes_encrypted"),
    ("patient_allergies", "allergen_encrypted"),
    ("patient_lab_results", "notes_encrypted"),
    ("patient_consent_records", "consent_text_shown_encrypted"),
]

_FERNET_PREFIX = "gAAAA"


def _existing_columns(bind, table: str) -> set[str]:
    """Return the set of column names on ``table`` (empty if the table is absent)."""
    insp = sa.inspect(bind)
    try:
        return {c["name"] for c in insp.get_columns(table)}
    except Exception:
        return set()


def _encrypt_rows(bind, table: str, columns: list[str]) -> None:
    """Encrypt existing plaintext in ``columns``; skip values already encrypted."""
    _frozen_module = _frozen("encryption_20261005")
    get_encryptor = _frozen_module.get_encryptor

    enc = get_encryptor()
    cols = [c for c in columns if c in _existing_columns(bind, table)]
    if not cols:
        return

    col_list = ", ".join(cols)
    rows = bind.execute(sa.text(f"SELECT id, {col_list} FROM {table}")).fetchall()
    for row in rows:
        m = row._mapping
        updates: dict[str, str] = {}
        for c in cols:
            val = m[c]
            if val is not None and val != "" and not str(val).startswith(_FERNET_PREFIX):
                updates[c] = enc.encrypt(str(val))
        if updates:
            set_clause = ", ".join(f"{c} = :{c}" for c in updates)
            params: dict = dict(updates)
            params["row_id"] = m["id"]
            bind.execute(sa.text(f"UPDATE {table} SET {set_clause} WHERE id = :row_id"), params)


def _decrypt_rows(bind, table: str, columns: list[str]) -> None:
    """Reverse of :func:`_encrypt_rows`: decrypt Fernet values back to plaintext."""
    _frozen_module = _frozen("encryption_20261005")
    get_encryptor = _frozen_module.get_encryptor

    enc = get_encryptor()
    cols = [c for c in columns if c in _existing_columns(bind, table)]
    if not cols:
        return

    col_list = ", ".join(cols)
    rows = bind.execute(sa.text(f"SELECT id, {col_list} FROM {table}")).fetchall()
    for row in rows:
        m = row._mapping
        updates: dict[str, str] = {}
        for c in cols:
            val = m[c]
            if val is not None and str(val).startswith(_FERNET_PREFIX):
                updates[c] = enc.decrypt(str(val))
        if updates:
            set_clause = ", ".join(f"{c} = :{c}" for c in updates)
            params: dict = dict(updates)
            params["row_id"] = m["id"]
            bind.execute(sa.text(f"UPDATE {table} SET {set_clause} WHERE id = :row_id"), params)


def upgrade() -> None:
    bind = op.get_bind()

    # 1) Widen VARCHAR columns so Fernet ciphertext fits.
    for table, cols in _WIDEN_TO_512.items():
        present = _existing_columns(bind, table)
        for name, old_len, nullable in cols:
            if name in present:
                op.alter_column(
                    table,
                    name,
                    existing_type=sa.String(length=old_len),
                    type_=sa.String(length=512),
                    existing_nullable=nullable,
                )

    # 2) Encrypt existing rows in-place (idempotent; skips already-encrypted values).
    for table, cols in _ENCRYPTED_FIELDS.items():
        _encrypt_rows(bind, table, cols)

    # 3) Drop v951's vestigial, never-adopted *_encrypted columns (if present).
    for table, col in _V951_COLUMNS:
        if col in _existing_columns(bind, table):
            op.drop_column(table, col)


def downgrade() -> None:
    bind = op.get_bind()

    # 1) Re-create v951's columns (empty, matching original LargeBinary definition).
    for table, col in _V951_COLUMNS:
        if table in sa.inspect(bind).get_table_names() and col not in _existing_columns(
            bind, table
        ):
            op.add_column(table, sa.Column(col, sa.LargeBinary(), nullable=True))

    # 2) Decrypt ciphertext back to plaintext BEFORE narrowing the columns,
    #    otherwise the width reduction below would truncate/raise on ciphertext.
    for table, cols in _ENCRYPTED_FIELDS.items():
        _decrypt_rows(bind, table, cols)

    # 3) Narrow VARCHAR columns back to their original widths.
    for table, cols in _WIDEN_TO_512.items():
        present = _existing_columns(bind, table)
        for name, old_len, nullable in cols:
            if name in present:
                op.alter_column(
                    table,
                    name,
                    existing_type=sa.String(length=512),
                    type_=sa.String(length=old_len),
                    existing_nullable=nullable,
                )
