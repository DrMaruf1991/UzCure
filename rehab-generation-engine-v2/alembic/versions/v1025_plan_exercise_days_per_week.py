"""v1025: add plan_exercises.days_per_week (structured scheduling truth).

The task scheduler could not parse the localized free-text `frequency` label
(uz/ru/en) and silently ran weekly-dosed exercises EVERY day — a clinical
dose-transformation bug (e.g. "Haftada 3 marta" / "3 times per week" -> 7×/week).
`days_per_week` (1–7; 7 = daily) is the structured, language-independent
scheduling truth the compiler now reads. Nullable so legacy rows fall back to
the deterministic multilingual frequency parser.

Idempotent: only adds the column if it is missing.

Revision ID: v1025_plan_exercise_days_per_week
Revises: v1024_caregiver_user_id_nullable
Create Date: 2026-07-08
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import Column, Integer, inspect


revision = "v1025_plan_exercise_days_per_week"
down_revision = "v1024_caregiver_user_id_nullable"
branch_labels = None
depends_on = None

_TABLE = "plan_exercises"
_COL = "days_per_week"


def _has_column(bind) -> bool:
    if _TABLE not in inspect(bind).get_table_names():
        return True  # nothing to do; treat as present
    return any(c["name"] == _COL for c in inspect(bind).get_columns(_TABLE))


def upgrade() -> None:
    bind = op.get_bind()
    if _TABLE not in inspect(bind).get_table_names():
        return
    if not _has_column(bind):
        op.add_column(_TABLE, Column(_COL, Integer, nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if _TABLE not in inspect(bind).get_table_names():
        return
    if any(c["name"] == _COL for c in inspect(bind).get_columns(_TABLE)):
        op.drop_column(_TABLE, _COL)
