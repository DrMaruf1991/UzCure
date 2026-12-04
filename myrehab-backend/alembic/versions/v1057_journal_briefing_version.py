"""Mark which prompt version wrote each journal-feed briefing.

Revision ID: v1057_journal_briefing_version
Revises: v1056_cme_event_authorship
Create Date: 2026-08-07

WHY THIS COLUMN EXISTS
----------------------
The briefing prompt used to open "You are writing ... for a board-certified
rehabilitation physician", so a cardiology guideline was retrieved correctly and
then rewritten INTO a rehabilitation frame by the model. Captured live:

    RU: "Скринируйте всех пациентов РЕАБИЛИТАЦИИ при АД >=130/80"

The prompt is fixed and deployed. But the prompt only runs on NEWLY INGESTED
rows, and ingestion dedupes by PMID — a re-run reported `pmids_returned: 10,
ingested: 0`, meaning nothing was rewritten. Every row already in the table
keeps the old framing forever.

A backfill therefore needs to know WHICH rows are stale. Without a marker the
only options are "re-run everything on every pass" (unbounded LLM spend, and
non-idempotent) or "guess from the text" (a regex over clinical prose, which
would rewrite correct rehab content for actual rehab doctors).

So each row records the prompt version that produced it. The backfill selects
rows below the current version, and a row it has rewritten is never picked up
again. NULL means "written before this column existed", i.e. the oldest and
most certainly stale rows.
"""

from alembic import op
from sqlalchemy import text

revision = "v1057_journal_briefing_version"
down_revision = "v1056_cme_event_authorship"
branch_labels = None
depends_on = None


def _has_column(conn, table: str, column: str) -> bool:
    return bool(
        conn.execute(
            text("SELECT 1 FROM information_schema.columns WHERE table_name=:t AND column_name=:c"),
            {"t": table, "c": column},
        ).fetchone()
    )


def upgrade() -> None:
    conn = op.get_bind()
    if not _has_column(conn, "doctor_journal_feeds", "briefing_version"):
        # Deliberately NULLABLE with no default: existing rows must read as
        # "unknown, therefore stale". Backfilling a default of 1 here would
        # claim the old rows were written by version 1 of the FIXED prompt,
        # which is exactly backwards.
        op.execute("ALTER TABLE doctor_journal_feeds ADD COLUMN briefing_version SMALLINT")
    # Partial index: the backfill only ever scans the stale tail, and that tail
    # shrinks to nothing. A full index on a column that ends up all-one-value
    # would earn nothing.
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_djf_briefing_version_stale "
        "ON doctor_journal_feeds (id) "
        "WHERE briefing_version IS NULL OR briefing_version < 2"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_djf_briefing_version_stale")
    op.execute("ALTER TABLE doctor_journal_feeds DROP COLUMN IF EXISTS briefing_version")
