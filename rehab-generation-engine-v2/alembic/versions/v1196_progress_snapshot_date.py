"""A progress snapshot records when it was taken, as the model and the API say.

v101 created progress_snapshots.snapshot_date as `DATE NOT NULL` with no
default (raw SQL); v700's catch-up declared `timestamptz DEFAULT now()` but
skipped the existing table. The ORM model and the API read it as a timezone-aware
datetime the database fills (server_default now()), so every snapshot insert
sent no value and failed NOT NULL: POST progress snapshot answered 500.
The column becomes what every reader expects; existing dates are kept as that
day's midnight UTC; NOT NULL stays.
"""
from alembic import op
import sqlalchemy as sa

revision = "v1196_progress_snapshot_date"
down_revision = "v1195_education_review_lifetime"
branch_labels = None
depends_on = None


def _column():
    columns = {row["name"]: row for row in sa.inspect(op.get_bind()).get_columns("progress_snapshots")}
    return columns.get("snapshot_date")


def upgrade():
    column = _column()
    if column is None:
        raise RuntimeError("progress_snapshots.snapshot_date is required")
    if isinstance(column["type"], sa.Date) and not isinstance(column["type"], sa.DateTime):
        op.execute("ALTER TABLE progress_snapshots ALTER COLUMN snapshot_date TYPE timestamptz "
                   "USING (snapshot_date::timestamp AT TIME ZONE 'UTC')")
    op.execute("ALTER TABLE progress_snapshots ALTER COLUMN snapshot_date SET DEFAULT now()")
    op.execute("ALTER TABLE progress_snapshots ALTER COLUMN snapshot_date SET NOT NULL")


def downgrade():
    # A date column cannot hold the time a snapshot was taken; refuse when any has one
    # (a midnight-UTC value converts back exactly, as upgrade() wrote it from a date).
    _history().refuse_if_present(
        op.get_bind(), "progress_snapshots",
        "snapshot_date <> ((snapshot_date AT TIME ZONE 'UTC')::date::timestamp AT TIME ZONE 'UTC')",
        "Snapshot times must be preserved; downgrade refused",
    )
    op.execute("ALTER TABLE progress_snapshots ALTER COLUMN snapshot_date DROP DEFAULT")
    op.execute("ALTER TABLE progress_snapshots ALTER COLUMN snapshot_date TYPE date "
               "USING ((snapshot_date AT TIME ZONE 'UTC')::date)")


def _history():
    """alembic/frozen/history_preservation_20261009.py, by path (DD-9)."""
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "frozen" / "history_preservation_20261009.py"
    spec = importlib.util.spec_from_file_location("_history_preservation_20261009", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
