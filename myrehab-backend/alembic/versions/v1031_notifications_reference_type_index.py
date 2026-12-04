"""v1031: partial index on notifications.reference_type

The inbox alert feed (GET /inbox, /inbox/summary, /inbox/unread-count — polled
by every logged-in client) filters notifications by ``reference_type`` (the
'alert_legacy' alert rows). That column had no index, so every poll seq-scanned
the whole notifications table. Small today, but it grows O(alerts) forever and
is one of the most frequently polled queries — so a partial index (only the rows
that carry a reference_type) is the correct preventive fix.

Partial + IF NOT EXISTS so this is a no-op when the index was already created
out-of-band (e.g. CREATE INDEX CONCURRENTLY in an ops shell). Global ops table —
no tenant/PHI columns, so no RLS.

Revision ID: v1031_notifications_reference_type_index
Revises: v1030_scheduler_job_runs
Create Date: 2026-07-13
"""

from __future__ import annotations

from alembic import op

revision = "v1031_notifications_reference_type_index"
down_revision = "v1030_scheduler_job_runs"
branch_labels = None
depends_on = None

_INDEX = "ix_notifications_reference_type"


def upgrade() -> None:
    # Plain (non-CONCURRENT) create: Alembic runs inside a transaction, and the
    # table is small, so the brief lock is negligible. IF NOT EXISTS keeps it
    # idempotent with a prior CONCURRENT create.
    op.execute(
        f"CREATE INDEX IF NOT EXISTS {_INDEX} "
        "ON notifications (reference_type) WHERE reference_type IS NOT NULL"
    )


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {_INDEX}")
