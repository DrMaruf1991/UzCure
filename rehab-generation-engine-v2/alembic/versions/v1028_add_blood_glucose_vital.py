"""v1028: add blood_glucose to patient_vital_signs

Blood glucose becomes a patient-self-recordable vital so a diabetic patient can
log it from the dashboard. It is monitored ONLY when the patient's plan carries a
``blood_glucose`` monitoring parameter (derived from their conditions), so a
non-diabetic is never alarmed — the gating lives in the plan, not here.

Nullable, additive; no backfill. Reverses cleanly.

Revision ID: v1028_add_blood_glucose_vital
Revises: v1027_drop_dead_hardcoded_clinical_tables
Create Date: 2026-07-10
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "v1028_add_blood_glucose_vital"
down_revision = "v1027_drop_dead_hardcoded_clinical_tables"
branch_labels = None
depends_on = None

_TABLE = "patient_vital_signs"
_COL = "blood_glucose"


def _has_column(insp, table: str, column: str) -> bool:
    if not insp.has_table(table):
        return False
    return any(c["name"] == column for c in insp.get_columns(table))


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if not _has_column(insp, _TABLE, _COL):
        op.add_column(_TABLE, sa.Column(_COL, sa.Numeric(5, 1), nullable=True))


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if _has_column(insp, _TABLE, _COL):
        op.drop_column(_TABLE, _COL)
