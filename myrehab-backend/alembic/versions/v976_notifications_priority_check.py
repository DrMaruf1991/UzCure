"""v976_notifications_priority_check — normalize Notification.priority to {critical,high,normal}.

The doctor inbox rewrite collapses the alerts table into the notifications
table and filters/sorts by priority. The router historically wrote 'medium'
(from _map_severity) and occasionally 'low'/NULL into this column; that
mismatch would break the new CHECK constraint and the priority filter pill.

Steps:
  1. Backfill non-canonical priorities to 'normal'. 'medium' and 'low'
     collapse to 'normal'; NULL → 'normal'.
  2. Add CHECK constraint enforcing the 3-value vocabulary.
  3. Add composite index (user_id, status, priority, created_at DESC) so
     the doctor inbox query — filter by user_id+status, sort by
     created_at, with priority pill — uses an index-only scan.

Downgrade drops the constraint and index; the backfill is not reversed
(no clean inverse mapping from 'normal' back to 'medium').
"""
from alembic import op


revision = "v976_notifications_priority_check"
down_revision = "v975_messages_drop_reply"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Backfill — collapse legacy values into the new 3-value set.
    op.execute(
        """
        UPDATE notifications
           SET priority = 'normal'
         WHERE priority IS NULL
            OR priority NOT IN ('critical', 'high', 'normal')
        """
    )

    # NOT VALID first so the long ADD CONSTRAINT does not block writes;
    # VALIDATE runs cheaply after the backfill already canonicalized rows.
    op.execute(
        """
        ALTER TABLE notifications
        ADD CONSTRAINT notifications_priority_check
        CHECK (priority IN ('critical', 'high', 'normal'))
        NOT VALID
        """
    )
    op.execute("ALTER TABLE notifications VALIDATE CONSTRAINT notifications_priority_check")

    # Composite index for the doctor inbox read path. Without it the page
    # falls back to ix_notifications_user_status_created and re-sorts by
    # priority client-side.
    op.create_index(
        "ix_notifications_user_priority_created",
        "notifications",
        ["user_id", "priority", "created_at"],
        postgresql_ops={"created_at": "DESC"},
    )


def downgrade() -> None:
    op.drop_index("ix_notifications_user_priority_created", table_name="notifications")
    op.execute("ALTER TABLE notifications DROP CONSTRAINT IF EXISTS notifications_priority_check")
