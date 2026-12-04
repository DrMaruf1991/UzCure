"""Remove exact duplicate caregiver alert history left by double fan-out.

Revision ID: v1083_dedupe_caregiver_alert_history
Revises: v1082_notification_recipient_rls

The dispatch defect fixed in 5035f1b wrote the same caregiver alert twice for
one clinical event.  Keeping both rows makes the caregiver reminders page show
every event twice even after the writer is corrected.  This migration removes
only byte-for-byte duplicate events for the same caregiver link and patient at
the exact same timestamp.  The oldest id remains canonical; any delivery/read
state recorded on its twins is preserved on that row before removal.
"""

from alembic import op
from sqlalchemy import text

revision = "v1083_dedupe_caregiver_alert_history"
down_revision = "v1082_notification_recipient_rls"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    bind.execute(
        text(
            """
            WITH duplicate_groups AS (
                SELECT
                    MIN(id) AS keep_id,
                    MIN(sent_at) FILTER (WHERE sent_at IS NOT NULL) AS first_sent_at,
                    MIN(read_at) FILTER (WHERE read_at IS NOT NULL) AS first_read_at,
                    MIN(sent_via) FILTER (WHERE sent_via IS NOT NULL) AS preserved_sent_via
                FROM caregiver_alerts
                GROUP BY caregiver_link_id, patient_id, alert_type, severity,
                         title, message, created_at
                HAVING COUNT(*) > 1
            )
            UPDATE caregiver_alerts AS kept
            SET sent_at = COALESCE(kept.sent_at, duplicate_groups.first_sent_at),
                read_at = COALESCE(kept.read_at, duplicate_groups.first_read_at),
                sent_via = COALESCE(kept.sent_via, duplicate_groups.preserved_sent_via)
            FROM duplicate_groups
            WHERE kept.id = duplicate_groups.keep_id
            """
        )
    )
    bind.execute(
        text(
            """
            DELETE FROM caregiver_alerts AS duplicate
            USING caregiver_alerts AS canonical
            WHERE duplicate.id > canonical.id
              AND duplicate.caregiver_link_id = canonical.caregiver_link_id
              AND duplicate.patient_id = canonical.patient_id
              AND duplicate.alert_type = canonical.alert_type
              AND duplicate.severity IS NOT DISTINCT FROM canonical.severity
              AND duplicate.title = canonical.title
              AND duplicate.message = canonical.message
              AND duplicate.created_at = canonical.created_at
            """
        )
    )


def downgrade() -> None:
    # Removed duplicate rows carried no independent clinical event. Recreating
    # false duplicate history would be unsafe and serves no rollback purpose.
    pass
