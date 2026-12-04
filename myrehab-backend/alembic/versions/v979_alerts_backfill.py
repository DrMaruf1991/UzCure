"""v979_alerts_backfill — copy Alert rows into notifications.

Phase 10 backfill — moves every row from the legacy `alerts` table into
`notifications` so the unified doctor inbox is the only source of truth.
The alerts table itself stays in place; v980 drops it after a release
cycle of stable reads from the new location.

Mapping:
  alerts.patient_id          → notifications.template_params.patient_id
                               + reference_type='patient'
                               + reference_id=patient_id
  alerts.type                → notification_type   (preserved verbatim)
  alerts.severity            → priority            (low/medium → normal,
                               high → high, critical → critical)
  alerts.message             → body                (plain text, stays as-is)
  alerts.is_resolved         → is_resolved
  alerts.acknowledged_at/by  → acknowledged_at/by
  alerts.resolved_at/by      → resolved_at/by
  alerts.created_at          → created_at

`user_id` resolved via DoctorPatient — the active doctor on the patient at
the time of the backfill. Patients with no active DoctorPatient relationship
are skipped (rare in production; rows still live in the alerts table for
audit and can be hand-migrated).

Idempotency: a synthetic reference shape
  reference_type='alert_legacy'
  reference_id=alert.id
is set so re-running the migration UPSERT-style skips already-backfilled
rows via WHERE NOT EXISTS.
"""
from alembic import op


revision = "v979_alerts_backfill"
down_revision = "v978_notification_ack_resolve"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO notifications (
            user_id, title, body, template_key, template_params,
            notification_type, priority, reference_type, reference_id,
            status, sent_at, read_at, created_at,
            is_resolved, acknowledged_at, acknowledged_by,
            resolved_at, resolved_by
        )
        SELECT
            dp.doctor_id                              AS user_id,
            COALESCE(LEFT(a.message, 200), '')        AS title,
            COALESCE(a.message, '')                   AS body,
            NULL                                       AS template_key,
            jsonb_build_object(
                'patient_id', a.patient_id,
                'legacy_alert_id', a.id,
                'legacy_severity', a.severity
            )                                          AS template_params,
            a.type                                     AS notification_type,
            CASE
                WHEN a.severity = 'critical' THEN 'critical'
                WHEN a.severity = 'high'     THEN 'high'
                ELSE 'normal'
            END                                        AS priority,
            'alert_legacy'                             AS reference_type,
            a.id                                       AS reference_id,
            CASE WHEN a.is_resolved THEN 'read' ELSE 'queued' END AS status,
            a.acknowledged_at                          AS sent_at,
            CASE WHEN a.is_resolved THEN a.resolved_at ELSE a.acknowledged_at END AS read_at,
            a.created_at                               AS created_at,
            a.is_resolved                              AS is_resolved,
            a.acknowledged_at                          AS acknowledged_at,
            a.acknowledged_by                          AS acknowledged_by,
            a.resolved_at                              AS resolved_at,
            a.resolved_by                              AS resolved_by
        FROM alerts a
        JOIN doctor_patient dp ON dp.patient_id = a.patient_id
        WHERE dp.status = 'active'
          AND NOT EXISTS (
              SELECT 1 FROM notifications n
              WHERE n.reference_type = 'alert_legacy'
                AND n.reference_id = a.id
          )
        """
    )


def downgrade() -> None:
    # Reverse the backfill — only rows marked `alert_legacy` get deleted so
    # other Notification data stays intact.
    op.execute(
        "DELETE FROM notifications WHERE reference_type = 'alert_legacy'"
    )
