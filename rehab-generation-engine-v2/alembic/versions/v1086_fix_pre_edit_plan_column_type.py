"""v1086_fix_pre_edit_plan_column_type

Repair `plan_generation_jobs.original_result_json`, which v1085 created as TEXT.

`EncryptedJSON` declares ``impl = LargeBinary`` and binds ciphertext BYTES —
`result_json` on this same table is BYTEA for that reason. A TEXT column
accepted the write and then raised TypeError on every read of the row, so a
single edit made the whole job unreadable: both GET /plans/jobs/{id} and
GET /plans/jobs/{id}/original returned 500 for it. Measured on production job
9933aca1 before this was written.

The column is converted, not dropped (E5, corrected 2026-10-05). psycopg2 binds
the ciphertext BYTES as a bytea literal, and PostgreSQL's assignment cast stored
its text form in the TEXT column: a backslash, "x", then the hex of the Fernet
token. That is lossless: decode(substr(value, 3), 'hex') returns exactly the
ciphertext the application wrote (measured on PostgreSQL 16). The first version
of this revision dropped the column, and every preserved pre-edit plan with it.
A value not in that form cannot be the application's write and becomes NULL;
by design this column is nullable and never backfilled, so a job with no
preserved original reports that honestly.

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
    op.execute(
        f"ALTER TABLE {TABLE} ALTER COLUMN {COLUMN} TYPE BYTEA USING "
        f"CASE WHEN {COLUMN} ~ " + r"'^\\x([0-9a-fA-F]{2})*$'" + " "
        f"THEN decode(substr({COLUMN}, 3), 'hex') END"
    )


def downgrade() -> None:
    # The BYTEA column is v1085's own (correct) shape and v1085's downgrade drops
    # it. Going back to the TEXT type that broke every read is not a state worth
    # reaching; dropping the column here destroyed every preserved original one
    # revision early.
    pass
