"""v1023: one daily_log per patient per day (unique constraint).

Every check-in path (daily check-in, symptom report, vitals, task feedback,
"something wrong") does a get-or-create of the DailyLog for a patient+day. Done as
a read-then-write (SELECT; if none INSERT) this races under concurrent requests
and inserts a DUPLICATE day-row, which double-counts the day in pain trends,
streaks and history. This adds uq_daily_logs_patient_log_date so duplicates are
impossible; the check-in handlers now upsert through an atomic helper
(app/services/daily_log_repo.get_or_create_daily_log) that re-reads the winner's
row on the unique violation.

Idempotent + populated-table-safe: existing duplicates (from past races) are
collapsed to the newest row per patient+day BEFORE the constraint is added; the
constraint is only created if absent.

Revision ID: v1023_daily_logs_unique_patient_date
Revises: v1022_audit_logs_hash_chain
Create Date: 2026-07-02
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import inspect, text


revision = "v1023_daily_logs_unique_patient_date"
down_revision = "v1022_audit_logs_hash_chain"
branch_labels = None
depends_on = None

_TABLE = "daily_logs"
_CONSTRAINT = "uq_daily_logs_patient_log_date"


def _has_unique(bind) -> bool:
    for uc in inspect(bind).get_unique_constraints(_TABLE):
        if uc.get("name") == _CONSTRAINT:
            return True
        if sorted(uc.get("column_names", [])) == ["log_date", "patient_id"]:
            return True
    return False


def upgrade() -> None:
    bind = op.get_bind()
    if _TABLE not in inspect(bind).get_table_names():
        return
    if _has_unique(bind):
        return

    # Collapse pre-existing duplicates: keep the newest row (max id) per
    # (patient_id, log_date), delete the rest. No table FKs reference daily_logs.id.
    bind.execute(
        text(
            """
            DELETE FROM daily_logs a
            USING daily_logs b
            WHERE a.patient_id = b.patient_id
              AND a.log_date = b.log_date
              AND a.id < b.id
            """
        )
    )
    op.create_unique_constraint(_CONSTRAINT, _TABLE, ["patient_id", "log_date"])


def downgrade() -> None:
    bind = op.get_bind()
    if _TABLE in inspect(bind).get_table_names() and _has_unique(bind):
        op.drop_constraint(_CONSTRAINT, _TABLE, type_="unique")
