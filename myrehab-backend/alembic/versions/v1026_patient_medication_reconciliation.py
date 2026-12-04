"""v1026: medication-reconciliation provenance on patient_medications.

Root fix for the audit's medication-reconciliation gate: an LLM-generated
`medication_schedule` was activated wholesale into `patient_medications` at plan
delivery (see plan_writer._create_patient_medications), and that active list is
the SAME record that (a) drives medication reminders and (b) is read back as the
patient's `known_medications` feeding the NEXT plan's drug-interaction / safety
reasoning. So an AI hallucination or omission silently became an authoritative,
doctor-attributed fact with no reconciliation.

This adds the provenance the gate needs:
  - `source`               : 'doctor' | 'ai_plan' | 'baseline' — who proposed it.
  - `reconciliation_status`: 'reconciled' | 'pending' | 'rejected' — whether a
                             doctor has confirmed it into the active record.

Defaults are deliberately TRUSTING for existing rows: every pre-existing
per-patient medication row was doctor-entered (or a prior AI row that already
went live under the old behavior), so it is backfilled source='doctor',
reconciliation_status='reconciled' and its is_active state is untouched. Only
NEW ai_plan rows written after this migration land 'pending' + inactive and must
be reconciled before they can go active.

Idempotent: only adds each column if missing.

Revision ID: v1026_patient_medication_reconciliation
Revises: v1025_plan_exercise_days_per_week
Create Date: 2026-07-08
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import Column, String, inspect


revision = "v1026_patient_medication_reconciliation"
down_revision = "v1025_plan_exercise_days_per_week"
branch_labels = None
depends_on = None

_TABLE = "patient_medications"
_COLS = {
    "source": "doctor",
    "reconciliation_status": "reconciled",
}


def _existing_columns(bind) -> set[str]:
    if _TABLE not in inspect(bind).get_table_names():
        return set()
    return {c["name"] for c in inspect(bind).get_columns(_TABLE)}


def upgrade() -> None:
    bind = op.get_bind()
    if _TABLE not in inspect(bind).get_table_names():
        return
    have = _existing_columns(bind)
    for col, default in _COLS.items():
        if col not in have:
            op.add_column(
                _TABLE,
                Column(col, String(20), nullable=False, server_default=default),
            )


def downgrade() -> None:
    bind = op.get_bind()
    if _TABLE not in inspect(bind).get_table_names():
        return
    have = _existing_columns(bind)
    for col in _COLS:
        if col in have:
            op.drop_column(_TABLE, col)
