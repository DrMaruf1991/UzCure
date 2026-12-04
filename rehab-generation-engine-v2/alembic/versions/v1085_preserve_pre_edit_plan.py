"""v1085_preserve_pre_edit_plan

Keep what the generator actually produced, once a clinician edits it.

`POST /plans/jobs/{id}/edit` writes the edited plan straight over
`result_json`. The job counts the edit in `edit_count` and keeps nothing else,
and no audit row is written anywhere for a plan edit — checked across the
feature and the audit tables.

So on a plan whose own payload declares `ai_disclosure.ai_generated = true` and
`requires_clinician_review = true`, the moment a doctor exercises that review
the AI's output ceases to exist. Afterwards nothing in the system can answer
"what did the model propose, and what did the clinician change?" — which is the
question an auditor, an incident review, or a regulator asks first about an
AI-assisted clinical artifact.

This adds one nullable column holding the ORIGINAL result, written once, on the
first edit only. Later edits do not touch it, so it always holds the generated
draft rather than the previous revision: the distinction that matters here is
model-vs-clinician, not revision-vs-revision.

Nullable and backfill-free by design. Jobs that already exist have no preserved
original and must report that honestly rather than have their current edited
result copied in and misrepresented as what the model produced.

Encrypted, because it is the same clinical content as `result_json`, which is
already `EncryptedJSON`. A preserved copy must not be the unencrypted one.

Revision ID: v1085_preserve_pre_edit_plan
Revises: v1084_plan_job_inbox_pagination_index
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "v1085_preserve_pre_edit_plan"
down_revision = "v1084_plan_job_inbox_pagination_index"
branch_labels = None
depends_on = None

TABLE = "plan_generation_jobs"
COLUMN = "original_result_json"


def _has_column(bind, table: str, column: str) -> bool:
    return column in {c["name"] for c in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    # Idempotent: this database has been repaired by hand before, so a column
    # that is already present must not fail the whole migration run.
    if _has_column(bind, TABLE, COLUMN):
        return
    op.add_column(
        TABLE,
        # LargeBinary, because EncryptedJSON declares impl = LargeBinary and
        # binds ciphertext BYTES. result_json on this same table is BYTEA for
        # exactly that reason. Getting this wrong produced a column that
        # accepted the write and then raised TypeError on every read of the
        # row — see v1086, which repairs databases where that shipped.
        sa.Column(COLUMN, sa.LargeBinary(), nullable=True),
    )


def downgrade() -> None:
    bind = op.get_bind()
    if _has_column(bind, TABLE, COLUMN):
        op.drop_column(TABLE, COLUMN)
