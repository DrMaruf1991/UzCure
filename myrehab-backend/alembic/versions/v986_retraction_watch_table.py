"""v986_retraction_watch_table — create the missing retraction_watch table.

The `RetractionWatch` model (`app/models/retraction_watch.py`) and its
`alembic/env.py` import shipped without a migration that creates the table,
so `retraction_prefilter` queried a non-existent relation in production:
`relation "retraction_watch" does not exist`. Each failed query poisoned the
request transaction ("current transaction is aborted ..."), which in turn
failed the journal-feed enrichment commit. The endpoint still returned 200
(enrichment is best-effort), but every doctor journal-feed request logged a
cascade of errors.

Global clinical reference data (retraction notices are not tenant-scoped):
no `clinic_id`, no FK.
"""
import sqlalchemy as sa
from alembic import op


revision = "v986_retraction_watch_table"
down_revision = "v985_drop_protocol_status"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "retraction_watch",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("pmid", sa.String(length=50), nullable=True),
        sa.Column("doi", sa.String(length=200), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=50), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("retraction_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("correction_doi", sa.String(length=200), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=True,
        ),
    )
    op.create_index("ix_retraction_watch_id", "retraction_watch", ["id"])
    op.create_index("ix_retraction_watch_pmid", "retraction_watch", ["pmid"])
    op.create_index("ix_retraction_watch_doi", "retraction_watch", ["doi"])


def downgrade() -> None:
    op.drop_index("ix_retraction_watch_doi", table_name="retraction_watch")
    op.drop_index("ix_retraction_watch_pmid", table_name="retraction_watch")
    op.drop_index("ix_retraction_watch_id", table_name="retraction_watch")
    op.drop_table("retraction_watch")
