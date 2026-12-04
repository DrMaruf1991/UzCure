"""v988_notifications_user_created_idx — index the patient notification list.

The patient list query filters by `user_id` and orders by `created_at DESC`
(with a `notification_type NOT IN (...)` + ephemeral `created_at` range on
top). The existing indexes lead with `(user_id, status|priority, created_at)`,
so `created_at` ordering for a plain user scan falls back to an in-memory
sort. A `(user_id, created_at DESC)` index lets Postgres serve the ordered,
paginated list straight from the index for patients with many rows.

Created CONCURRENTLY (outside a transaction via autocommit_block) so the
build does not lock the hot notifications table.
"""
from alembic import op


revision = "v988_notifications_user_created_idx"
down_revision = "v987_repair_uq_current_plan"
branch_labels = None
depends_on = None


INDEX_NAME = "ix_notifications_user_created"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} "
            f"ON notifications (user_id, created_at DESC)"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME}")
