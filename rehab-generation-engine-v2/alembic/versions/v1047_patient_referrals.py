"""Persist every supported field supplied by the referral-import workflow.

The pre-v1047 endpoint accepted referral source, reason, and urgency fields but
discarded them after creating the patient enrollment. That made a successful UI
response factually false: the referral itself did not exist in the database.

Narrative fields are stored as encrypted ciphertext-compatible TEXT/VARCHAR
columns. The table is clinic-scoped and receives its RLS policy in the same
migration, so it is never deployed without the database tenant backstop.

Revision ID: v1047_patient_referrals
Revises: v1046_invite_used_implies_accepted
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


revision = "v1047_patient_referrals"
down_revision = "v1046_invite_used_implies_accepted"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    op.create_table(
        "patient_referrals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "clinic_id",
            sa.Integer(),
            sa.ForeignKey("clinics.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "imported_by_doctor_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        # EncryptedString ciphertext columns.
        sa.Column("referring_institution", sa.String(length=1024), nullable=True),
        sa.Column("referring_doctor", sa.String(length=512), nullable=True),
        sa.Column("referring_department", sa.String(length=100), nullable=True),
        sa.Column("referral_date", sa.Date(), nullable=True),
        # EncryptedText ciphertext columns.
        sa.Column("reason_for_referral", sa.Text(), nullable=True),
        sa.Column("current_medications", sa.Text(), nullable=True),
        sa.Column("allergies", sa.Text(), nullable=True),
        sa.Column(
            "urgency",
            sa.String(length=20),
            nullable=False,
            server_default="routine",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.CheckConstraint(
            "urgency IN ('routine', 'urgent', 'emergency')",
            name="ck_patient_referrals_urgency",
        ),
    )
    op.create_index("ix_patient_referrals_clinic_id", "patient_referrals", ["clinic_id"])
    op.create_index("ix_patient_referrals_patient_id", "patient_referrals", ["patient_id"])
    op.create_index(
        "ix_patient_referrals_imported_by_doctor_id",
        "patient_referrals",
        ["imported_by_doctor_id"],
    )
    op.create_index("ix_patient_referrals_urgency", "patient_referrals", ["urgency"])

    _frozen_module = _frozen("rls_20261005")
    apply_rls_policies = _frozen_module.apply_rls_policies

    apply_rls_policies(bind)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.drop_table("patient_referrals")
