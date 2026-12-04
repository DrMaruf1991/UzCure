"""v980_alerts_orphan_backfill — pick up alerts whose patient has no active DoctorPatient.

The v979 backfill required `doctor_patient.status='active'`. In production
most patients pass through completed / transferred states, leaving their
historical alerts orphaned. v980 attaches those alerts to the most recent
DoctorPatient row regardless of status — losing zero rows.

Idempotent: the same `reference_type='alert_legacy'` NOT EXISTS guard from
v979 prevents double-insertion.

Tenant-safe: the doctor is chosen ONLY among DoctorPatient rows in the
patient's own clinic (`dp.clinic_id = p.clinic_id`). Without this scope a
patient with DoctorPatient rows in multiple clinics could route a legacy alert
(PHI in body) to a doctor in the wrong clinic. Alerts with no doctor in the
patient's clinic are intentionally skipped rather than cross-routed.
"""
from alembic import op


revision = "v980_alerts_orphan_backfill"
down_revision = "v979_alerts_backfill"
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
            latest_dp.doctor_id                       AS user_id,
            COALESCE(LEFT(a.message, 200), '')        AS title,
            COALESCE(a.message, '')                   AS body,
            NULL                                       AS template_key,
            jsonb_build_object(
                'patient_id', a.patient_id,
                'legacy_alert_id', a.id,
                'legacy_severity', a.severity,
                'legacy_dp_status', latest_dp.status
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
        JOIN patients p ON p.id = a.patient_id
        JOIN LATERAL (
            SELECT dp.doctor_id, dp.status
              FROM doctor_patient dp
             WHERE dp.patient_id = a.patient_id
               AND dp.clinic_id = p.clinic_id
             ORDER BY (dp.status = 'active') DESC, dp.created_at DESC
             LIMIT 1
        ) latest_dp ON TRUE
        WHERE NOT EXISTS (
            SELECT 1 FROM notifications n
            WHERE n.reference_type = 'alert_legacy'
              AND n.reference_id = a.id
        )
        """
    )


def downgrade() -> None:
    # No-op: the rows this added carry `reference_type='alert_legacy'` too,
    # so the v979 downgrade already removes them. Explicit DELETE here
    # would clear any rows v979 still owns.
    pass
