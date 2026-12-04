"""v1032: drop three orphaned tables (no rows in prod, no code references)

equity_metrics, registry_gap_tracker, and table_changelog were provisioned but
never wired up: a repo-wide grep finds zero reads/writes outside their own model
files, and a prod check confirmed 0 rows in all three. They are removed here, and
their dead model files deleted, per the "delete dead" cleanup mandate.

Reversible: downgrade recreates the three tables from their original schemas
(the definitions are inlined here since the models are being deleted). Global
ops tables — no tenant/PHI columns, so no RLS.

Revision ID: v1032_drop_orphan_tables
Revises: v1031_notifications_reference_type_index
Create Date: 2026-07-13
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = "v1032_drop_orphan_tables"
down_revision = "v1031_notifications_reference_type_index"
branch_labels = None
depends_on = None

_TABLES = ("equity_metrics", "registry_gap_tracker", "table_changelog")


def upgrade() -> None:
    existing = set(inspect(op.get_bind()).get_table_names())
    for tbl in _TABLES:
        if tbl in existing:
            op.drop_table(tbl)


# The exact DDL of the dropped tables as `alembic upgrade v1031_notifications_reference_type_index` leaves them on
# PostgreSQL 16 (pg_dump, frozen 2026-10-05). The downgrade rebuilt them by hand without their id indexes, so v1015's downgrade kept indexes it had created (E5 per-revision downgrade audit). The schema is restored; the
# dropped rows are not.
_FROZEN_DDL = (
    ('equity_metrics', 'CREATE TABLE equity_metrics (\n    id integer NOT NULL,\n    date date NOT NULL,\n    period_type character varying(20),\n    region_code character varying(50),\n    region_type character varying(20),\n    total_patients integer,\n    active_patients integer,\n    new_registrations integer,\n    rural_patients integer,\n    urban_patients integer,\n    male_patients integer,\n    female_patients integer,\n    online_patients integer,\n    offline_patients integer,\n    uzbek_patients integer,\n    russian_patients integer,\n    age_18_30 integer,\n    age_31_50 integer,\n    age_51_65 integer,\n    age_65_plus integer,\n    plan_completion_rate_rural double precision,\n    plan_completion_rate_urban double precision,\n    plan_completion_rate_male double precision,\n    plan_completion_rate_female double precision,\n    pain_reduction_rural double precision,\n    pain_reduction_urban double precision,\n    tug_improvement_rural double precision,\n    tug_improvement_urban double precision,\n    avg_time_to_first_session_rural double precision,\n    avg_time_to_first_session_urban double precision,\n    dropout_rate_rural double precision,\n    dropout_rate_urban double precision,\n    adverse_events_rural integer,\n    adverse_events_urban integer,\n    flare_rate_rural double precision,\n    flare_rate_urban double precision,\n    estimated_hospital_days_saved integer,\n    estimated_specialist_consults_saved integer,\n    cost_per_recovered_patient double precision,\n    detailed_breakdown json,\n    created_at timestamp with time zone DEFAULT now(),\n    updated_at timestamp with time zone DEFAULT now()\n);'),
    ('equity_metrics', 'CREATE SEQUENCE equity_metrics_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('equity_metrics', 'ALTER SEQUENCE equity_metrics_id_seq OWNED BY equity_metrics.id;'),
    ('registry_gap_tracker', 'CREATE TABLE registry_gap_tracker (\n    id integer NOT NULL,\n    condition_icd10 character varying(10) NOT NULL,\n    phase character varying(30) NOT NULL,\n    specialty character varying(50),\n    gap_type character varying(30) NOT NULL,\n    detected_count integer,\n    first_detected timestamp with time zone DEFAULT now(),\n    last_detected timestamp with time zone DEFAULT now(),\n    assigned_to character varying(100),\n    status character varying(20),\n    resolved_at timestamp with time zone\n);'),
    ('registry_gap_tracker', 'CREATE SEQUENCE registry_gap_tracker_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('registry_gap_tracker', 'ALTER SEQUENCE registry_gap_tracker_id_seq OWNED BY registry_gap_tracker.id;'),
    ('table_changelog', 'CREATE TABLE table_changelog (\n    id integer NOT NULL,\n    table_name character varying(50) NOT NULL,\n    record_id integer NOT NULL,\n    field_changed character varying(100) NOT NULL,\n    old_value text,\n    new_value text,\n    change_reason text NOT NULL,\n    changed_by character varying(100) NOT NULL,\n    approved_by character varying(100),\n    approval_status character varying(20),\n    effective_at timestamp with time zone,\n    changed_at timestamp with time zone DEFAULT now()\n);'),
    ('table_changelog', 'CREATE SEQUENCE table_changelog_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('table_changelog', 'ALTER SEQUENCE table_changelog_id_seq OWNED BY table_changelog.id;'),
    ('equity_metrics', "ALTER TABLE ONLY equity_metrics ALTER COLUMN id SET DEFAULT nextval('equity_metrics_id_seq'::regclass);"),
    ('registry_gap_tracker', "ALTER TABLE ONLY registry_gap_tracker ALTER COLUMN id SET DEFAULT nextval('registry_gap_tracker_id_seq'::regclass);"),
    ('table_changelog', "ALTER TABLE ONLY table_changelog ALTER COLUMN id SET DEFAULT nextval('table_changelog_id_seq'::regclass);"),
    ('equity_metrics', 'ALTER TABLE ONLY equity_metrics\n    ADD CONSTRAINT equity_metrics_pkey PRIMARY KEY (id);'),
    ('registry_gap_tracker', 'ALTER TABLE ONLY registry_gap_tracker\n    ADD CONSTRAINT registry_gap_tracker_pkey PRIMARY KEY (id);'),
    ('table_changelog', 'ALTER TABLE ONLY table_changelog\n    ADD CONSTRAINT table_changelog_pkey PRIMARY KEY (id);'),
    ('registry_gap_tracker', 'ALTER TABLE ONLY registry_gap_tracker\n    ADD CONSTRAINT uq_registry_gap UNIQUE (condition_icd10, phase, gap_type);'),
    ('equity_metrics', 'CREATE INDEX ix_equity_metrics_date ON equity_metrics USING btree (date);'),
    ('equity_metrics', 'CREATE INDEX ix_equity_metrics_id ON equity_metrics USING btree (id);'),
    ('equity_metrics', 'CREATE INDEX ix_equity_metrics_region_code ON equity_metrics USING btree (region_code);'),
    ('equity_metrics', 'CREATE INDEX ix_equity_metrics_region_type ON equity_metrics USING btree (region_type);'),
    ('registry_gap_tracker', 'CREATE INDEX ix_registry_gap_tracker_condition_icd10 ON registry_gap_tracker USING btree (condition_icd10);'),
    ('registry_gap_tracker', 'CREATE INDEX ix_registry_gap_tracker_id ON registry_gap_tracker USING btree (id);'),
    ('table_changelog', 'CREATE INDEX ix_table_changelog_id ON table_changelog USING btree (id);'),
    ('table_changelog', 'CREATE INDEX ix_table_changelog_table_name ON table_changelog USING btree (table_name);'),
)


def downgrade() -> None:
    import sqlalchemy as _sa

    present = set(_sa.inspect(op.get_bind()).get_table_names())
    missing = {table for table, _ in _FROZEN_DDL if table not in present}
    for table, statement in _FROZEN_DDL:
        if table in missing:
            op.execute(statement)
