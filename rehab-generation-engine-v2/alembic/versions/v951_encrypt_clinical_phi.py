"""v951: encrypted columns for clinical PHI on patient sub-tables.

Brings the PHI encryption pattern (already used on `patients.name/phone/
diagnosis`) to clinical sub-tables that hold equivalent PHI in plaintext.

Approach: add new `*_encrypted` columns of the existing app-level
`EncryptedString` storage type (LargeBinary at the DB level — the encryption
happens in `app/core/encryption.py`). App code reads/writes the encrypted
columns going forward. Plaintext columns stay for now so reads keep
working; a follow-up migration drops the plaintext columns once every
reader has migrated.

Tables touched:
  patient_medications.medication_name → medication_name_encrypted
  patient_medications.notes           → notes_encrypted
  patient_allergies.allergen          → allergen_encrypted
  patient_lab_results.notes           → notes_encrypted
  patient_consent_records.consent_text_shown → consent_text_shown_encrypted

Vital signs (BP, HR, SpO2) are numeric and harder to query when encrypted;
treated as patient-bound but NOT encrypted at column level. Access control
must be enforced at the application layer.

Revision ID: v951_encrypt_clinical_phi
Revises: v950_strip_patient_drug_props
Create Date: 2026-05-05
"""
import sqlalchemy as sa
from alembic import op


revision = "v951_encrypt_clinical_phi"
down_revision = "v950_strip_patient_drug_props"
branch_labels = None
depends_on = None


_ADD = (
    ("patient_medications", "medication_name_encrypted", sa.LargeBinary()),
    ("patient_medications", "notes_encrypted", sa.LargeBinary()),
    ("patient_allergies", "allergen_encrypted", sa.LargeBinary()),
    ("patient_lab_results", "notes_encrypted", sa.LargeBinary()),
    ("patient_consent_records", "consent_text_shown_encrypted", sa.LargeBinary()),
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    for table, column, sa_type in _ADD:
        if table not in existing_tables:
            continue
        existing_cols = {c["name"] for c in inspector.get_columns(table)}
        if column in existing_cols:
            continue
        op.add_column(table, sa.Column(column, sa_type, nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    for table, column, _ in reversed(_ADD):
        if table not in existing_tables:
            continue
        existing_cols = {c["name"] for c in inspector.get_columns(table)}
        if column not in existing_cols:
            continue
        op.drop_column(table, column)
