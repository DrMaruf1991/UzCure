"""v1024: caregiver_links.caregiver_user_id must be NULLABLE.

The ORM models this column as nullable (app/models/caregiver.py): a caregiver
INVITE is created before the caregiver has a user account — caregiver_user_id is
set only when they accept. The migrated (production) schema had it NOT NULL, so
the invite path (POST /api/caregivers/my/caregivers -> add_caregiver, which
inserts a CaregiverLink with caregiver_user_id unset) succeeded on the ORM test
schema but raised a NOT NULL violation on live. This drops the NOT NULL so the
live schema matches the ORM and the invite flow works.

Idempotent: only drops NOT NULL if currently set.

Revision ID: v1024_caregiver_user_id_nullable
Revises: v1023_daily_logs_unique_patient_date
Create Date: 2026-07-02
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import inspect


revision = "v1024_caregiver_user_id_nullable"
down_revision = "v1023_daily_logs_unique_patient_date"
branch_labels = None
depends_on = None

_TABLE = "caregiver_links"
_COL = "caregiver_user_id"


def _is_nullable(bind) -> bool:
    for c in inspect(bind).get_columns(_TABLE):
        if c["name"] == _COL:
            return bool(c["nullable"])
    return True


def upgrade() -> None:
    bind = op.get_bind()
    if _TABLE not in inspect(bind).get_table_names():
        return
    if not _is_nullable(bind):
        op.alter_column(_TABLE, _COL, nullable=True)


def downgrade() -> None:
    # Intentionally a no-op: re-adding NOT NULL would reject pending invites
    # (caregiver_user_id IS NULL) and reintroduce the live break.
    pass
