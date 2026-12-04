"""v960: drop redundant PHI columns from patients.

PHI (full_name, phone) is canonical on users. Phase 1/2 of the centralization
work moved every read/write through patient.user. The backfill script
backfill_user_phi_from_patient.py must be run with --apply on the target
database before this migration to avoid losing values for orphan rows.

Drops:
  - patients.name, patients.name_hash
  - patients.phone, patients.phone_hash
  - patients.caregiver_name, patients.caregiver_phone

Keeps:
  - patients.diagnosis (clinical context, not identity PHI)
  - patients.has_caregiver, patients.caregiver_relationship (non-PHI)

Caregiver name/phone fields will be re-encrypted on caregiver_links in a
later phase; the patients-table copies are removed here because they are
unused by application code.

Revision ID: v960_drop_patient_pii_columns
Revises: v959_drug_rules_review_hotfix
Create Date: 2026-05-16
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "v960_drop_patient_pii_columns"
down_revision = "v959_drug_rules_review_hotfix"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Hard gate: never drop name PHI while any patient still holds a value that
    # has NOT been migrated onto its user. The downgrade only re-adds empty
    # columns, so an un-run backfill here means permanent, unrecoverable PHI
    # loss for orphan rows. Make the backfill a precondition, not a docstring.
    bind = op.get_bind()
    # NB: the user name column is `encrypted_full_name` (renamed/encrypted in
    # v828); `full_name` is only an ORM property, not a real column — querying
    # it here would raise UndefinedColumn and abort the migration.
    orphan_count = bind.execute(
        sa.text(
            """
            SELECT count(*)
              FROM patients p
              JOIN users u ON u.id = p.user_id
             WHERE p.name IS NOT NULL
               AND u.encrypted_full_name IS NULL
            """
        )
    ).scalar()
    if orphan_count and int(orphan_count) > 0:
        raise RuntimeError(
            f"v960 aborted: {orphan_count} patient(s) still carry name PHI not "
            "present on their user. Run "
            "`python -m app.scripts.backfill_user_phi_from_patient --apply` "
            "against this database before applying v960."
        )

    op.drop_index("ix_patients_name_hash", table_name="patients")
    op.drop_index("ix_patients_phone_hash", table_name="patients")

    op.drop_column("patients", "name")
    op.drop_column("patients", "name_hash")
    op.drop_column("patients", "phone")
    op.drop_column("patients", "phone_hash")
    op.drop_column("patients", "caregiver_name")
    op.drop_column("patients", "caregiver_phone")


def downgrade() -> None:
    op.add_column("patients", sa.Column("name", sa.String(length=512), nullable=True))
    op.add_column("patients", sa.Column("name_hash", sa.String(length=64), nullable=True))
    op.add_column("patients", sa.Column("phone", sa.String(length=512), nullable=True))
    op.add_column("patients", sa.Column("phone_hash", sa.String(length=64), nullable=True))
    op.add_column("patients", sa.Column("caregiver_name", sa.String(length=512), nullable=True))
    op.add_column("patients", sa.Column("caregiver_phone", sa.String(length=512), nullable=True))

    op.create_index("ix_patients_name_hash", "patients", ["name_hash"])
    op.create_index("ix_patients_phone_hash", "patients", ["phone_hash"])
