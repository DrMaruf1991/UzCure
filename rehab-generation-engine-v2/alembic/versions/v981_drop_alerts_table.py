"""v981_drop_alerts_table — final removal of the legacy alerts table.

Phase 10 wrap-up. The Alert model + every reader/writer has migrated to
Notification (with `is_resolved` / `acknowledged_*` / `resolved_*` columns
from v978 and the v979/v980 backfill ensuring zero data loss).

Drop strategy: single statement, transactional. The backfill already
preserved every row inside notifications with `reference_type='alert_legacy'`
so downgrade is meaningless (it would need a separate re-population from
notifications, which is out of scope).

Downgrade (E5, corrected 2026-10-05): re-creates the table exactly as v980 leaves
it (frozen DDL below) and restores every alert from its `alert_legacy`
notification, so v979's downgrade (which deletes those notifications) loses
nothing. The first version recreated a bare shape with no rows: a downgrade
through v979 destroyed every legacy alert. Not restorable because v979 never
copied them: alerts.doctor_id and alerts.is_read/read_at (NULL / false);
clinic_id is taken from the patient.
"""
from alembic import op
import sqlalchemy as sa


revision = "v981_drop_alerts_table"
down_revision = "v980_alerts_orphan_backfill"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index("ix_alerts_patient_resolved_created", table_name="alerts")
    op.drop_index("ix_alerts_patient_resolved_type", table_name="alerts")
    op.drop_table("alerts")


# alerts as `alembic upgrade v980_alerts_orphan_backfill` leaves it on
# PostgreSQL 16 (pg_dump, frozen 2026-10-05).
_FROZEN_DDL = (
    ('alerts', "CREATE TABLE alerts (\n    id integer NOT NULL,\n    patient_id integer NOT NULL,\n    doctor_id integer,\n    alert_type character varying(50),\n    message text NOT NULL,\n    severity character varying(20) DEFAULT 'medium'::character varying,\n    is_read boolean DEFAULT false,\n    read_at timestamp with time zone,\n    created_at timestamp with time zone DEFAULT now(),\n    clinic_id integer DEFAULT 1,\n    type character varying(50) NOT NULL,\n    is_resolved boolean DEFAULT false NOT NULL,\n    acknowledged_at timestamp without time zone,\n    acknowledged_by integer,\n    resolved_at timestamp without time zone,\n    resolved_by integer\n);"),
    ('alerts', 'CREATE SEQUENCE alerts_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('alerts', 'ALTER SEQUENCE alerts_id_seq OWNED BY alerts.id;'),
    ('alerts', "ALTER TABLE ONLY alerts ALTER COLUMN id SET DEFAULT nextval('alerts_id_seq'::regclass);"),
    ('alerts', 'ALTER TABLE ONLY alerts\n    ADD CONSTRAINT alerts_pkey PRIMARY KEY (id);'),
    ('alerts', 'CREATE INDEX ix_alerts_acknowledged_by ON alerts USING btree (acknowledged_by);'),
    ('alerts', 'CREATE INDEX ix_alerts_clinic_id ON alerts USING btree (clinic_id);'),
    ('alerts', 'CREATE INDEX ix_alerts_patient_id ON alerts USING btree (patient_id);'),
    ('alerts', 'CREATE INDEX ix_alerts_patient_resolved_created ON alerts USING btree (patient_id, is_resolved, created_at);'),
    ('alerts', 'CREATE INDEX ix_alerts_patient_resolved_type ON alerts USING btree (patient_id, is_resolved, type);'),
    ('alerts', 'CREATE INDEX ix_alerts_resolved_by ON alerts USING btree (resolved_by);'),
    ('alerts', 'ALTER TABLE ONLY alerts\n    ADD CONSTRAINT alerts_clinic_id_fkey FOREIGN KEY (clinic_id) REFERENCES clinics(id);'),
    ('alerts', 'ALTER TABLE ONLY alerts\n    ADD CONSTRAINT alerts_doctor_id_fkey FOREIGN KEY (doctor_id) REFERENCES users(id);'),
    ('alerts', 'ALTER TABLE ONLY alerts\n    ADD CONSTRAINT alerts_patient_id_fkey FOREIGN KEY (patient_id) REFERENCES patients(id) ON DELETE CASCADE;'),
)


def downgrade() -> None:
    for _, statement in _FROZEN_DDL:
        op.execute(statement)
    op.execute(
        """
        INSERT INTO alerts (
            id, patient_id, clinic_id, type, alert_type, severity, message,
            is_resolved, created_at, acknowledged_at, acknowledged_by,
            resolved_at, resolved_by
        )
        SELECT DISTINCT ON (n.reference_id)
            n.reference_id,
            (n.template_params->>'patient_id')::integer,
            p.clinic_id,
            n.notification_type,
            n.notification_type,
            COALESCE(n.template_params->>'legacy_severity', 'medium'),
            n.body,
            n.is_resolved,
            n.created_at,
            n.acknowledged_at::timestamp,
            n.acknowledged_by,
            n.resolved_at::timestamp,
            n.resolved_by
        FROM notifications n
        JOIN patients p ON p.id = (n.template_params->>'patient_id')::integer
        WHERE n.reference_type = 'alert_legacy'
        ORDER BY n.reference_id, n.id
        """
    )
    op.execute(
        "SELECT setval('alerts_id_seq', GREATEST((SELECT COALESCE(max(id), 0) FROM alerts), 1), "
        "(SELECT max(id) IS NOT NULL FROM alerts))"
    )
