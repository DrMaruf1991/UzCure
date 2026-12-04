"""v1029: drop the dead medication_schedules table

`medication_schedules` was the v1.0 medication API's storage (doctor sets med
times → patient reads schedule → reminder cron). It was superseded by
`patient_medications` (the reconciliation-gated record that actually drives the
medication reminder / missed-dose crons, the safety `known_medications`, and the
patient medication UI). Nothing live read `medication_schedules`:

  * the `/api/medication-schedule` router had no client (web/mobile/landing) —
    the frontend calls `/api/patient-medications/*` exclusively;
  * no service, worker or scheduler queried the table;
  * the plan writer wrote it at approve and toggled it at deliver, but those
    were dead double-writes with no reader.

The ORM model, the endpoint router (+ its mount), the plan-writer writes, and
the RLS registration were removed in the same change, so leaving the table would
be ORM-less "migration-only" drift — exactly what the schema-drift gate freezes
at zero. Dropping it here keeps ORM and DB in sync.

On a fresh database the table is empty. In production it holds only AI-derived
per-plan medication copies, all of which are regenerable from the plan and none
of which any live path reads. No incoming foreign keys reference it (verified),
so the drop is safe and idempotent. Reversible only by restore — ensure a backup
exists before deploying (standard for a destructive migration). downgrade() is a
documented no-op (recreating the empty table would restore no data and only
reintroduce the drift), mirroring v1027.

Revision ID: v1029_drop_dead_medication_schedules
Revises: v1028_add_blood_glucose_vital
Create Date: 2026-07-10
"""

from __future__ import annotations

import logging

from alembic import op
from sqlalchemy import inspect

# revision identifiers, used by Alembic.
revision = "v1029_drop_dead_medication_schedules"
down_revision = "v1028_add_blood_glucose_vital"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")


def upgrade() -> None:
    conn = op.get_bind()
    insp = inspect(conn)
    if "medication_schedules" in set(insp.get_table_names()):
        op.drop_table("medication_schedules")
        logger.info("v1029: dropped dead medication_schedules table")
    else:
        logger.info("v1029: medication_schedules already absent (no-op)")


# The exact DDL of the dropped tables as `alembic upgrade v1028_add_blood_glucose_vital` leaves them on
# PostgreSQL 16 (pg_dump, frozen 2026-10-05). The downgrade was a no-op, so v806's downgrade dropped a table that did not exist and stopped `alembic downgrade base` (E5 no-op downgrades). The schema is restored; the
# dropped rows are not.
_FROZEN_DDL = (
    ('medication_schedules', 'CREATE TABLE medication_schedules (\n    id integer NOT NULL,\n    patient_id integer NOT NULL,\n    plan_id integer,\n    drug_name character varying(200) NOT NULL,\n    dose character varying(100),\n    route character varying(50),\n    drug_class character varying(100),\n    time_slot character varying(20) NOT NULL,\n    scheduled_time time without time zone NOT NULL,\n    label character varying(100),\n    instructions_en text,\n    instructions_ru text,\n    instructions_uz text,\n    exercise_gap_minutes integer,\n    exercise_gap_reason character varying(200),\n    is_active boolean,\n    notify_patient boolean,\n    notify_caregiver boolean,\n    set_by integer,\n    created_at timestamp with time zone DEFAULT now(),\n    updated_at timestamp with time zone DEFAULT now(),\n    clinic_id integer\n);'),
    ('medication_schedules', 'CREATE SEQUENCE medication_schedules_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('medication_schedules', 'ALTER SEQUENCE medication_schedules_id_seq OWNED BY medication_schedules.id;'),
    ('medication_schedules', "ALTER TABLE ONLY medication_schedules ALTER COLUMN id SET DEFAULT nextval('medication_schedules_id_seq'::regclass);"),
    ('medication_schedules', 'ALTER TABLE ONLY medication_schedules\n    ADD CONSTRAINT medication_schedules_pkey PRIMARY KEY (id);'),
    ('medication_schedules', 'CREATE INDEX ix_med_schedule_patient_active ON medication_schedules USING btree (patient_id, is_active);'),
    ('medication_schedules', 'CREATE INDEX ix_medication_schedules_clinic_id ON medication_schedules USING btree (clinic_id);'),
    ('medication_schedules', 'CREATE INDEX ix_medication_schedules_patient_id ON medication_schedules USING btree (patient_id);'),
    ('medication_schedules', 'CREATE INDEX ix_medication_schedules_plan_id ON medication_schedules USING btree (plan_id);'),
    ('medication_schedules', 'CREATE INDEX ix_medication_schedules_set_by ON medication_schedules USING btree (set_by);'),
    ('medication_schedules', 'ALTER TABLE ONLY medication_schedules\n    ADD CONSTRAINT medication_schedules_clinic_id_fkey FOREIGN KEY (clinic_id) REFERENCES clinics(id) ON DELETE CASCADE;'),
    ('medication_schedules', 'ALTER TABLE ONLY medication_schedules\n    ADD CONSTRAINT medication_schedules_patient_id_fkey FOREIGN KEY (patient_id) REFERENCES patients(id) ON DELETE CASCADE;'),
    ('medication_schedules', 'ALTER TABLE ONLY medication_schedules\n    ADD CONSTRAINT medication_schedules_plan_id_fkey FOREIGN KEY (plan_id) REFERENCES rehab_plans(id) ON DELETE SET NULL;'),
    ('medication_schedules', 'ALTER TABLE ONLY medication_schedules\n    ADD CONSTRAINT medication_schedules_set_by_fkey FOREIGN KEY (set_by) REFERENCES users(id);'),
)


def downgrade() -> None:
    import sqlalchemy as _sa

    present = set(_sa.inspect(op.get_bind()).get_table_names())
    missing = {table for table, _ in _FROZEN_DDL if table not in present}
    for table, statement in _FROZEN_DDL:
        if table in missing:
            op.execute(statement)
