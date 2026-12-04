"""v948: drop dead orphan tables (no readers, no writers, no FK).

Confirmed dead in `docs/db_architecture_review.md` section 3:
  - active_plan_mutex          — replaced by pg_try_advisory_lock
  - plan_generation_cache      — caching disabled in v2
  - safe_fallback_used_log     — fallback removed in v2
  - registry_gap_tracker       — telemetry, no readers
  - system_health_log          — diagnostic, no readers
  - table_changelog            — diagnostic, no readers
  - sync_versions              — diagnostic, no readers
  - equity_metrics             — analytics scaffold, no readers
  - generation_configs         — config moved to env

These tables are dropped destructively. Downgrade re-creates the bare
shell (column types only) for rollback safety; data is not recoverable.

Revision ID: v948_drop_dead_tables
Revises: v947_tenancy_denorm_batch3
Create Date: 2026-05-05
"""
import sqlalchemy as sa
from alembic import op


revision = "v948_drop_dead_tables"
down_revision = "v947_tenancy_denorm_batch3"
branch_labels = None
depends_on = None


_DEAD_TABLES = (
    "active_plan_mutex",
    "plan_generation_cache",
    "safe_fallback_used_log",
    "registry_gap_tracker",
    "system_health_log",
    "table_changelog",
    "sync_versions",
    "equity_metrics",
    "generation_configs",
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing = set(inspector.get_table_names())
    for tbl in _DEAD_TABLES:
        if tbl in existing:
            op.drop_table(tbl)


# The exact DDL of the dropped tables as `alembic upgrade v947_tenancy_denorm_batch3` leaves them on
# PostgreSQL 16 (pg_dump, frozen 2026-10-05). The downgrade used to create
# placeholder shells (id, placeholder, created_at), so v921's downgrade found safe_fallback_used_log without its columns and stopped `alembic downgrade base` (E5 downgrade chain). The schema is restored; the dropped rows are not.
_FROZEN_DDL = (
    ('active_plan_mutex', 'CREATE TABLE active_plan_mutex (\n    patient_id integer NOT NULL,\n    active_plan_id uuid,\n    generation_lock_until timestamp with time zone,\n    locked_by_user_id integer,\n    locked_at timestamp with time zone,\n    clinic_id integer\n);'),
    ('active_plan_mutex', 'CREATE SEQUENCE active_plan_mutex_patient_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('active_plan_mutex', 'ALTER SEQUENCE active_plan_mutex_patient_id_seq OWNED BY active_plan_mutex.patient_id;'),
    ('equity_metrics', "CREATE TABLE equity_metrics (\n    id integer NOT NULL,\n    date date NOT NULL,\n    period_type character varying(20) DEFAULT 'daily'::character varying,\n    region_code character varying(50),\n    region_type character varying(20),\n    total_patients integer DEFAULT 0,\n    active_patients integer DEFAULT 0,\n    new_registrations integer DEFAULT 0,\n    rural_patients integer DEFAULT 0,\n    urban_patients integer DEFAULT 0,\n    male_patients integer DEFAULT 0,\n    female_patients integer DEFAULT 0,\n    online_patients integer DEFAULT 0,\n    offline_patients integer DEFAULT 0,\n    uzbek_patients integer DEFAULT 0,\n    russian_patients integer DEFAULT 0,\n    age_18_30 integer DEFAULT 0,\n    age_31_50 integer DEFAULT 0,\n    age_51_65 integer DEFAULT 0,\n    age_65_plus integer DEFAULT 0,\n    plan_completion_rate_rural double precision,\n    plan_completion_rate_urban double precision,\n    plan_completion_rate_male double precision,\n    plan_completion_rate_female double precision,\n    pain_reduction_rural double precision,\n    pain_reduction_urban double precision,\n    tug_improvement_rural double precision,\n    tug_improvement_urban double precision,\n    avg_time_to_first_session_rural double precision,\n    avg_time_to_first_session_urban double precision,\n    dropout_rate_rural double precision,\n    dropout_rate_urban double precision,\n    adverse_events_rural integer DEFAULT 0,\n    adverse_events_urban integer DEFAULT 0,\n    flare_rate_rural double precision,\n    flare_rate_urban double precision,\n    estimated_hospital_days_saved integer DEFAULT 0,\n    estimated_specialist_consults_saved integer DEFAULT 0,\n    cost_per_recovered_patient double precision,\n    detailed_breakdown jsonb,\n    created_at timestamp with time zone DEFAULT now(),\n    updated_at timestamp with time zone DEFAULT now()\n);"),
    ('equity_metrics', 'CREATE SEQUENCE equity_metrics_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('equity_metrics', 'ALTER SEQUENCE equity_metrics_id_seq OWNED BY equity_metrics.id;'),
    ('generation_configs', 'CREATE TABLE generation_configs (\n    id integer NOT NULL,\n    specialty character varying(50) NOT NULL,\n    temperature double precision,\n    max_tokens integer,\n    require_evidence boolean,\n    is_active boolean,\n    created_at timestamp with time zone DEFAULT now()\n);'),
    ('generation_configs', 'CREATE SEQUENCE generation_configs_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('generation_configs', 'ALTER SEQUENCE generation_configs_id_seq OWNED BY generation_configs.id;'),
    ('plan_generation_cache', 'CREATE TABLE plan_generation_cache (\n    id integer NOT NULL,\n    idempotency_key character varying(32) NOT NULL,\n    user_id integer NOT NULL,\n    response_json text NOT NULL,\n    created_at timestamp with time zone DEFAULT now(),\n    expires_at timestamp with time zone NOT NULL\n);'),
    ('plan_generation_cache', 'CREATE SEQUENCE plan_generation_cache_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('plan_generation_cache', 'ALTER SEQUENCE plan_generation_cache_id_seq OWNED BY plan_generation_cache.id;'),
    ('registry_gap_tracker', "CREATE TABLE registry_gap_tracker (\n    id integer NOT NULL,\n    condition_icd10 character varying(10) NOT NULL,\n    phase character varying(30) NOT NULL,\n    specialty character varying(50),\n    gap_type character varying(30) NOT NULL,\n    detected_count integer DEFAULT 1,\n    first_detected timestamp with time zone DEFAULT now(),\n    last_detected timestamp with time zone DEFAULT now(),\n    assigned_to character varying(100),\n    status character varying(20) DEFAULT 'OPEN'::character varying,\n    resolved_at timestamp with time zone\n);"),
    ('registry_gap_tracker', 'CREATE SEQUENCE registry_gap_tracker_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('registry_gap_tracker', 'ALTER SEQUENCE registry_gap_tracker_id_seq OWNED BY registry_gap_tracker.id;'),
    ('safe_fallback_used_log', 'CREATE TABLE safe_fallback_used_log (\n    id integer NOT NULL,\n    plan_id uuid NOT NULL,\n    patient_id integer NOT NULL,\n    fallback_id character varying(40) NOT NULL,\n    reason character varying(50) NOT NULL,\n    condition_icd10 character varying(10),\n    phase character varying(30),\n    exercises_attempted integer,\n    exercises_excluded_by character varying[],\n    created_at timestamp with time zone DEFAULT now()\n);'),
    ('safe_fallback_used_log', 'CREATE SEQUENCE safe_fallback_used_log_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('safe_fallback_used_log', 'ALTER SEQUENCE safe_fallback_used_log_id_seq OWNED BY safe_fallback_used_log.id;'),
    ('sync_versions', 'CREATE TABLE sync_versions (\n    id integer NOT NULL,\n    table_name character varying(100) NOT NULL,\n    record_id integer NOT NULL,\n    operation character varying(10) NOT NULL,\n    version integer NOT NULL,\n    data_hash character varying(64),\n    user_id integer,\n    created_at timestamp with time zone DEFAULT now()\n);'),
    ('sync_versions', 'CREATE SEQUENCE sync_versions_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('sync_versions', 'ALTER SEQUENCE sync_versions_id_seq OWNED BY sync_versions.id;'),
    ('system_health_log', 'CREATE TABLE system_health_log (\n    id integer NOT NULL,\n    event_type character varying(30) NOT NULL,\n    service character varying(50) NOT NULL,\n    severity character varying(10) NOT NULL,\n    details json,\n    resolved_at timestamp with time zone,\n    created_at timestamp with time zone DEFAULT now()\n);'),
    ('system_health_log', 'CREATE SEQUENCE system_health_log_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('system_health_log', 'ALTER SEQUENCE system_health_log_id_seq OWNED BY system_health_log.id;'),
    ('table_changelog', "CREATE TABLE table_changelog (\n    id integer NOT NULL,\n    table_name character varying(50) NOT NULL,\n    record_id integer NOT NULL,\n    field_changed character varying(100) NOT NULL,\n    old_value text,\n    new_value text,\n    change_reason text NOT NULL,\n    changed_by character varying(100) NOT NULL,\n    approved_by character varying(100),\n    approval_status character varying(20) DEFAULT 'PENDING'::character varying,\n    effective_at timestamp with time zone,\n    changed_at timestamp with time zone DEFAULT now()\n);"),
    ('table_changelog', 'CREATE SEQUENCE table_changelog_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('table_changelog', 'ALTER SEQUENCE table_changelog_id_seq OWNED BY table_changelog.id;'),
    ('active_plan_mutex', "ALTER TABLE ONLY active_plan_mutex ALTER COLUMN patient_id SET DEFAULT nextval('active_plan_mutex_patient_id_seq'::regclass);"),
    ('equity_metrics', "ALTER TABLE ONLY equity_metrics ALTER COLUMN id SET DEFAULT nextval('equity_metrics_id_seq'::regclass);"),
    ('generation_configs', "ALTER TABLE ONLY generation_configs ALTER COLUMN id SET DEFAULT nextval('generation_configs_id_seq'::regclass);"),
    ('plan_generation_cache', "ALTER TABLE ONLY plan_generation_cache ALTER COLUMN id SET DEFAULT nextval('plan_generation_cache_id_seq'::regclass);"),
    ('registry_gap_tracker', "ALTER TABLE ONLY registry_gap_tracker ALTER COLUMN id SET DEFAULT nextval('registry_gap_tracker_id_seq'::regclass);"),
    ('safe_fallback_used_log', "ALTER TABLE ONLY safe_fallback_used_log ALTER COLUMN id SET DEFAULT nextval('safe_fallback_used_log_id_seq'::regclass);"),
    ('sync_versions', "ALTER TABLE ONLY sync_versions ALTER COLUMN id SET DEFAULT nextval('sync_versions_id_seq'::regclass);"),
    ('system_health_log', "ALTER TABLE ONLY system_health_log ALTER COLUMN id SET DEFAULT nextval('system_health_log_id_seq'::regclass);"),
    ('table_changelog', "ALTER TABLE ONLY table_changelog ALTER COLUMN id SET DEFAULT nextval('table_changelog_id_seq'::regclass);"),
    ('active_plan_mutex', 'ALTER TABLE ONLY active_plan_mutex\n    ADD CONSTRAINT active_plan_mutex_pkey PRIMARY KEY (patient_id);'),
    ('equity_metrics', 'ALTER TABLE ONLY equity_metrics\n    ADD CONSTRAINT equity_metrics_pkey PRIMARY KEY (id);'),
    ('generation_configs', 'ALTER TABLE ONLY generation_configs\n    ADD CONSTRAINT generation_configs_pkey PRIMARY KEY (id);'),
    ('generation_configs', 'ALTER TABLE ONLY generation_configs\n    ADD CONSTRAINT generation_configs_specialty_key UNIQUE (specialty);'),
    ('plan_generation_cache', 'ALTER TABLE ONLY plan_generation_cache\n    ADD CONSTRAINT plan_generation_cache_pkey PRIMARY KEY (id);'),
    ('registry_gap_tracker', 'ALTER TABLE ONLY registry_gap_tracker\n    ADD CONSTRAINT registry_gap_tracker_pkey PRIMARY KEY (id);'),
    ('safe_fallback_used_log', 'ALTER TABLE ONLY safe_fallback_used_log\n    ADD CONSTRAINT safe_fallback_used_log_pkey PRIMARY KEY (id);'),
    ('sync_versions', 'ALTER TABLE ONLY sync_versions\n    ADD CONSTRAINT sync_versions_pkey PRIMARY KEY (id);'),
    ('system_health_log', 'ALTER TABLE ONLY system_health_log\n    ADD CONSTRAINT system_health_log_pkey PRIMARY KEY (id);'),
    ('table_changelog', 'ALTER TABLE ONLY table_changelog\n    ADD CONSTRAINT table_changelog_pkey PRIMARY KEY (id);'),
    ('registry_gap_tracker', 'ALTER TABLE ONLY registry_gap_tracker\n    ADD CONSTRAINT uq_registry_gap UNIQUE (condition_icd10, phase, gap_type);'),
    ('safe_fallback_used_log', 'CREATE INDEX idx_sflog_reason ON safe_fallback_used_log USING btree (reason);'),
    ('active_plan_mutex', 'CREATE INDEX ix_active_plan_mutex_clinic_id ON active_plan_mutex USING btree (clinic_id);'),
    ('equity_metrics', 'CREATE INDEX ix_equity_metrics_date ON equity_metrics USING btree (date);'),
    ('equity_metrics', 'CREATE INDEX ix_equity_metrics_region_code ON equity_metrics USING btree (region_code);'),
    ('equity_metrics', 'CREATE INDEX ix_equity_metrics_region_type ON equity_metrics USING btree (region_type);'),
    ('plan_generation_cache', 'CREATE INDEX ix_plan_cache_key_expires ON plan_generation_cache USING btree (idempotency_key, expires_at);'),
    ('plan_generation_cache', 'CREATE INDEX ix_plan_gen_cache_expires ON plan_generation_cache USING btree (expires_at);'),
    ('plan_generation_cache', 'CREATE UNIQUE INDEX ix_plan_gen_cache_key ON plan_generation_cache USING btree (idempotency_key);'),
    ('plan_generation_cache', 'CREATE INDEX ix_plan_gen_cache_user ON plan_generation_cache USING btree (user_id);'),
    ('plan_generation_cache', 'CREATE INDEX ix_plan_generation_cache_created_at ON plan_generation_cache USING btree (created_at);'),
    ('safe_fallback_used_log', 'CREATE INDEX ix_safe_fallback_used_log_fallback_id ON safe_fallback_used_log USING btree (fallback_id);'),
    ('sync_versions', 'CREATE INDEX ix_sync_table ON sync_versions USING btree (table_name);'),
    ('sync_versions', 'CREATE INDEX ix_sync_version ON sync_versions USING btree (version);'),
    ('table_changelog', 'CREATE INDEX ix_table_changelog_table_name ON table_changelog USING btree (table_name);'),
    ('active_plan_mutex', 'ALTER TABLE ONLY active_plan_mutex\n    ADD CONSTRAINT active_plan_mutex_clinic_id_fkey FOREIGN KEY (clinic_id) REFERENCES clinics(id) ON DELETE CASCADE;'),
    ('safe_fallback_used_log', 'ALTER TABLE ONLY safe_fallback_used_log\n    ADD CONSTRAINT safe_fallback_used_log_plan_id_fkey FOREIGN KEY (plan_id) REFERENCES evidence_ledger(plan_id);'),
)


def downgrade() -> None:
    present = set(sa.inspect(op.get_bind()).get_table_names())
    missing = {table for table, _ in _FROZEN_DDL if table not in present}
    for table, statement in _FROZEN_DDL:
        if table in missing:
            op.execute(statement)
