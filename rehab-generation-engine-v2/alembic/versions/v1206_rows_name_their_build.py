"""v1206: every generation and ledger row names the build that wrote it (D8).

LIVE preview 2026-10-08: llm_usage_logs.engine_version NULL on all 373 rows and
no engine or image identity on plan_generation_jobs, plan_generation_calls or
retrieval_embedding_calls, so 28 jobs over at least nine container generations
could not be attributed to an engine.

engine_commit  the engine commit the image was built from (GIT_COMMIT_SHA);
image_id       the deployed image id, sha256:<64 hex> (UZCURE_IMAGE_ID).

Both come from app.core.runtime_identity. Additive and nullable: historical
rows stay NULL (their identity is unknown and is not reconstructed). The tables'
existing grants and row-level policies cover the new columns. Downgrade drops them.

Revision ID: v1206_rows_name_their_build
Revises: v1205_daily_log_reviews
"""

import sqlalchemy as sa

from alembic import op

revision = "v1206_rows_name_their_build"
down_revision = "v1205_daily_log_reviews"
branch_labels = None
depends_on = None

TABLES = ("plan_generation_jobs", "plan_generation_calls", "retrieval_embedding_calls")
COLUMNS = (("engine_commit", sa.String(40)), ("image_id", sa.String(71)))


def upgrade() -> None:
    for table in TABLES:
        with op.batch_alter_table(table) as batch:
            for name, kind in COLUMNS:
                batch.add_column(sa.Column(name, kind, nullable=True))


def downgrade() -> None:
    # Which build wrote a paid call is provenance, as v1193's usage basis is:
    # historical rows are NULL by design, a recorded identity is never dropped.
    bind = op.get_bind()
    for table in TABLES:
        _history().refuse_if_present(
            bind, table, "engine_commit IS NOT NULL OR image_id IS NOT NULL",
            "Recorded build identity must be preserved; downgrade refused",
        )
    for table in reversed(TABLES):
        with op.batch_alter_table(table) as batch:
            for name, _ in reversed(COLUMNS):
                batch.drop_column(name)


def _history():
    """alembic/frozen/history_preservation_20261009.py, by path (DD-9)."""
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "frozen" / "history_preservation_20261009.py"
    spec = importlib.util.spec_from_file_location("_history_preservation_20261009", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
