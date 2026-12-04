"""v1086_fix_pre_edit_plan_column_type

Repair `plan_generation_jobs.original_result_json`, which v1085 created as TEXT.

`EncryptedJSON` declares ``impl = LargeBinary`` and binds ciphertext BYTES —
`result_json` on this same table is BYTEA for that reason. A TEXT column
accepted the write and then raised TypeError on every read of the row, so a
single edit made the whole job unreadable: both GET /plans/jobs/{id} and
GET /plans/jobs/{id}/original returned 500 for it. Measured on production job
9933aca1 before this was written.

The column is dropped and recreated rather than cast. Any value written into
the TEXT column is ciphertext that was mangled on the way in and cannot be
decrypted, so there is nothing to preserve — and by design this column is
nullable and never backfilled: a job with no preserved original must report
that honestly rather than have anything substituted for it.

Idempotent both ways: it inspects the current type and does nothing when the
column is already BYTEA, so a database created after v1085 was corrected runs
this as a no-op.

Revision ID: v1086_fix_pre_edit_plan_column_type
Revises: v1085_preserve_pre_edit_plan
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "v1086_fix_pre_edit_plan_column_type"
down_revision = "v1085_preserve_pre_edit_plan"
branch_labels = None
depends_on = None

TABLE = "plan_generation_jobs"
COLUMN = "original_result_json"


def _column(bind):
    for column in sa.inspect(bind).get_columns(TABLE):
        if column["name"] == COLUMN:
            return column
    return None


def _is_binary(column) -> bool:
    return "BYTEA" in str(column["type"]).upper() or "BLOB" in str(column["type"]).upper()


def upgrade() -> None:
    bind = op.get_bind()
    column = _column(bind)
    if column is None:
        # v1085 did not run (or was rolled back): create it correctly.
        op.add_column(TABLE, sa.Column(COLUMN, sa.LargeBinary(), nullable=True))
        return
    if _is_binary(column):
        return  # already correct
    op.drop_column(TABLE, COLUMN)
    op.add_column(TABLE, sa.Column(COLUMN, sa.LargeBinary(), nullable=True))


def downgrade() -> None:
    # Deliberately not reinstating the broken TEXT column: going back to a type
    # that corrupts every row it touches is not a state worth being able to
    # reach. Dropping is the honest inverse.
    bind = op.get_bind()
    if _column(bind) is not None:
        op.drop_column(TABLE, COLUMN)
