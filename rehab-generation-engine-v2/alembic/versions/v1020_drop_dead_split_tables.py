"""v1020: drop the 6 dead v949 split tables and 2 redundant columns

THE 6 TABLES (rehab_plan_approvals, rehab_plan_baselines,
rehab_plan_generation_meta, rehab_plan_governance, rehab_plan_lifecycle,
rehab_plan_safety_audit) are the abandoned v949 "split rehab_plans" refactor.
v949 created them AND backfilled a COPY of rehab_plans into them, but:
  * no ORM model maps any of them,
  * no application code reads or writes the TABLES (verified: no raw SQL targets
    them; the `rehab_plan_lifecycle` *service module* is unrelated to the table),
  * nothing references them (no incoming foreign keys).
The authoritative data lives in `rehab_plans`; these hold only a stale, unread,
redundant duplicate. Dropping them resolves the inverse TABLE drift and removes
duplicated patient data (PHI hygiene). On a fresh database they are empty (the
v949 backfill copies 0 rows when rehab_plans is empty); in production they hold a
per-plan copy that is dropped here intentionally. Reversible only by restore --
ensure a database backup exists before deploying (standard for a destructive
migration). downgrade() is a documented no-op (recreating empty duplicate tables
would restore no data and only reintroduce the drift).

THE 2 COLUMNS:
  * patient_medications.dosage -- superseded by the modeled `dose` column. v816
    already copied the values forward (SET dose = COALESCE(dose, dosage)), so the
    data is preserved in `dose`. Dropped only after a guard confirms no row would
    lose data (dose empty while dosage set); if any such row exists the column is
    KEPT and logged.
  * users.is_public_doctor_profile -- superseded by the `doctors` table (v801);
    uniformly true (v712 default + backfill) and never read or written by app
    code. Dropped.

Revision ID: v1020_drop_dead_split_tables
Revises: v1019_drop_orphaned_columns
Create Date: 2026-06-23
"""

from __future__ import annotations

import logging

from alembic import op
from sqlalchemy import inspect, text

# revision identifiers, used by Alembic.
revision = "v1020_drop_dead_split_tables"
down_revision = "v1019_drop_orphaned_columns"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

_DEAD_SPLIT_TABLES: list[str] = [
    "rehab_plan_approvals",
    "rehab_plan_baselines",
    "rehab_plan_generation_meta",
    "rehab_plan_governance",
    "rehab_plan_lifecycle",
    "rehab_plan_safety_audit",
]


def _has_column(insp, table: str, column: str) -> bool:
    if not insp.has_table(table):
        return False
    return any(c["name"] == column for c in insp.get_columns(table))


def upgrade() -> None:
    conn = op.get_bind()
    insp = inspect(conn)

    # 1) patient_medications.dosage -- redundant; guarded non-lossy drop.
    if _has_column(insp, "patient_medications", "dosage"):
        would_lose = conn.execute(
            text(
                "SELECT 1 FROM patient_medications "
                "WHERE dosage IS NOT NULL AND (dose IS NULL OR dose = '') LIMIT 1"
            )
        ).first()
        if would_lose is not None:
            logger.warning(
                "v1020: KEPT patient_medications.dosage -- a row has dosage set "
                "but dose empty; review before dropping (no data lost)."
            )
        else:
            op.drop_column("patient_medications", "dosage")

    # 2) users.is_public_doctor_profile -- redundant (doctors table, v801); unread.
    if _has_column(insp, "users", "is_public_doctor_profile"):
        op.drop_column("users", "is_public_doctor_profile")

    # 3) the 6 dead v949 split tables -- idempotent; no incoming FKs.
    existing = set(insp.get_table_names())
    dropped = 0
    for table in _DEAD_SPLIT_TABLES:
        if table in existing:
            op.drop_table(table)
            dropped += 1
    logger.info("v1020: dropped %d dead v949 split table(s)", dropped)


# The exact DDL of the dropped tables as `alembic upgrade v1019_drop_orphaned_columns` leaves them on
# PostgreSQL 16 (pg_dump, frozen 2026-10-05). The downgrade was a no-op, so v949's downgrade dropped tables that did not exist and stopped `alembic downgrade base` (E5 no-op downgrades). The two columns are restored as `alembic upgrade v1019_drop_orphaned_columns` leaves them (_FROZEN_COLUMNS): users.is_public_doctor_profile with its DEFAULT true (every row held true); patient_medications.dosage empty, its values live on in `dose`. The schema is restored; the
# dropped rows are not.
_FROZEN_COLUMNS = (
    ('patient_medications', 'dosage', 'ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS dosage character varying(100)'),
    ('users', 'is_public_doctor_profile', 'ALTER TABLE users ADD COLUMN IF NOT EXISTS is_public_doctor_profile boolean DEFAULT true'),
)
_FROZEN_DDL = (
    ('rehab_plan_approvals', 'CREATE TABLE rehab_plan_approvals (\n    id integer NOT NULL,\n    plan_id integer NOT NULL,\n    is_approved boolean,\n    approved_at timestamp with time zone,\n    approved_by_id integer,\n    approval_checklist json,\n    delay_approval_threshold_days integer,\n    requires_review boolean,\n    reviewed_at timestamp with time zone,\n    reviewed_by_id integer,\n    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP\n);'),
    ('rehab_plan_approvals', 'CREATE SEQUENCE rehab_plan_approvals_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('rehab_plan_approvals', 'ALTER SEQUENCE rehab_plan_approvals_id_seq OWNED BY rehab_plan_approvals.id;'),
    ('rehab_plan_baselines', 'CREATE TABLE rehab_plan_baselines (\n    id integer NOT NULL,\n    plan_id integer NOT NULL,\n    baseline_adl_score character varying(50),\n    baseline_endurance character varying(50),\n    baseline_mobility character varying(50),\n    baseline_pain_score integer,\n    weight_bearing_status character varying(50),\n    rom_restrictions text,\n    bleeding_risk boolean,\n    fall_risk boolean,\n    frailty_risk boolean,\n    osteoporosis_risk boolean,\n    risk_level character varying(30),\n    supervision_level character varying(30),\n    activity_precautions text,\n    red_flags text,\n    stop_criteria text,\n    short_term_goals text,\n    long_term_goals text,\n    emergency_protocol text,\n    clinical_interpretation text\n);'),
    ('rehab_plan_baselines', 'CREATE SEQUENCE rehab_plan_baselines_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('rehab_plan_baselines', 'ALTER SEQUENCE rehab_plan_baselines_id_seq OWNED BY rehab_plan_baselines.id;'),
    ('rehab_plan_generation_meta', 'CREATE TABLE rehab_plan_generation_meta (\n    id integer NOT NULL,\n    plan_id integer NOT NULL,\n    engine_version character varying(20),\n    ai_provider character varying(50),\n    ai_confidence_level character varying(30),\n    ai_raw_response text,\n    provider_used character varying(50),\n    plan_hash character varying(64),\n    prompt_hash character varying(64),\n    phase_blueprint_key character varying(64),\n    is_fallback boolean,\n    render_mode character varying(30),\n    generation_timeout_s integer,\n    hallucination_score double precision,\n    hallucination_report json,\n    coverage_score double precision,\n    evidence_sources text,\n    guideline_references json,\n    specialty_detected character varying(50),\n    discovery_tier character varying(30)\n);'),
    ('rehab_plan_generation_meta', 'CREATE SEQUENCE rehab_plan_generation_meta_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('rehab_plan_generation_meta', 'ALTER SEQUENCE rehab_plan_generation_meta_id_seq OWNED BY rehab_plan_generation_meta.id;'),
    ('rehab_plan_governance', 'CREATE TABLE rehab_plan_governance (\n    id integer NOT NULL,\n    plan_id integer NOT NULL,\n    governance_approved_by character varying(200),\n    governance_approval_date timestamp with time zone,\n    governance_review_due timestamp with time zone,\n    governance_safety_alerts json,\n    protocol_template_id character varying(100),\n    protocol_version character varying(20),\n    protocol_status character varying(20)\n);'),
    ('rehab_plan_governance', 'CREATE SEQUENCE rehab_plan_governance_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('rehab_plan_governance', 'ALTER SEQUENCE rehab_plan_governance_id_seq OWNED BY rehab_plan_governance.id;'),
    ('rehab_plan_lifecycle', 'CREATE TABLE rehab_plan_lifecycle (\n    id integer NOT NULL,\n    plan_id integer NOT NULL,\n    planned_start_date timestamp with time zone,\n    actual_start_date timestamp with time zone,\n    original_start_date timestamp with time zone,\n    earliest_start_days integer,\n    latest_start_days integer,\n    delay_count integer,\n    delay_reason character varying(50),\n    delay_notes text,\n    auto_alert_sent boolean,\n    patient_can_self_delay boolean,\n    is_paused boolean,\n    paused_at timestamp with time zone,\n    pause_reason character varying(50),\n    pause_notes text,\n    pause_count integer,\n    total_pause_days integer,\n    max_pause_days integer,\n    ramp_up_enabled boolean,\n    ramp_up_days integer,\n    schedule_shift_days integer,\n    delivered_at timestamp with time zone,\n    validated_at timestamp with time zone\n);'),
    ('rehab_plan_lifecycle', 'CREATE SEQUENCE rehab_plan_lifecycle_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('rehab_plan_lifecycle', 'ALTER SEQUENCE rehab_plan_lifecycle_id_seq OWNED BY rehab_plan_lifecycle.id;'),
    ('rehab_plan_safety_audit', 'CREATE TABLE rehab_plan_safety_audit (\n    id integer NOT NULL,\n    plan_id integer NOT NULL,\n    firewall_passed boolean,\n    safety_verdict character varying(20),\n    monitoring_validation_status character varying(30),\n    readiness_check_completed boolean,\n    readiness_check_passed boolean,\n    readiness_check_data json,\n    readiness_check_at timestamp with time zone,\n    audit_id character varying(36)\n);'),
    ('rehab_plan_safety_audit', 'CREATE SEQUENCE rehab_plan_safety_audit_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('rehab_plan_safety_audit', 'ALTER SEQUENCE rehab_plan_safety_audit_id_seq OWNED BY rehab_plan_safety_audit.id;'),
    ('rehab_plan_approvals', "ALTER TABLE ONLY rehab_plan_approvals ALTER COLUMN id SET DEFAULT nextval('rehab_plan_approvals_id_seq'::regclass);"),
    ('rehab_plan_baselines', "ALTER TABLE ONLY rehab_plan_baselines ALTER COLUMN id SET DEFAULT nextval('rehab_plan_baselines_id_seq'::regclass);"),
    ('rehab_plan_generation_meta', "ALTER TABLE ONLY rehab_plan_generation_meta ALTER COLUMN id SET DEFAULT nextval('rehab_plan_generation_meta_id_seq'::regclass);"),
    ('rehab_plan_governance', "ALTER TABLE ONLY rehab_plan_governance ALTER COLUMN id SET DEFAULT nextval('rehab_plan_governance_id_seq'::regclass);"),
    ('rehab_plan_lifecycle', "ALTER TABLE ONLY rehab_plan_lifecycle ALTER COLUMN id SET DEFAULT nextval('rehab_plan_lifecycle_id_seq'::regclass);"),
    ('rehab_plan_safety_audit', "ALTER TABLE ONLY rehab_plan_safety_audit ALTER COLUMN id SET DEFAULT nextval('rehab_plan_safety_audit_id_seq'::regclass);"),
    ('rehab_plan_approvals', 'ALTER TABLE ONLY rehab_plan_approvals\n    ADD CONSTRAINT rehab_plan_approvals_pkey PRIMARY KEY (id);'),
    ('rehab_plan_baselines', 'ALTER TABLE ONLY rehab_plan_baselines\n    ADD CONSTRAINT rehab_plan_baselines_pkey PRIMARY KEY (id);'),
    ('rehab_plan_generation_meta', 'ALTER TABLE ONLY rehab_plan_generation_meta\n    ADD CONSTRAINT rehab_plan_generation_meta_pkey PRIMARY KEY (id);'),
    ('rehab_plan_governance', 'ALTER TABLE ONLY rehab_plan_governance\n    ADD CONSTRAINT rehab_plan_governance_pkey PRIMARY KEY (id);'),
    ('rehab_plan_lifecycle', 'ALTER TABLE ONLY rehab_plan_lifecycle\n    ADD CONSTRAINT rehab_plan_lifecycle_pkey PRIMARY KEY (id);'),
    ('rehab_plan_safety_audit', 'ALTER TABLE ONLY rehab_plan_safety_audit\n    ADD CONSTRAINT rehab_plan_safety_audit_pkey PRIMARY KEY (id);'),
    ('rehab_plan_approvals', 'CREATE UNIQUE INDEX ix_rehab_plan_approvals_plan_id ON rehab_plan_approvals USING btree (plan_id);'),
    ('rehab_plan_baselines', 'CREATE UNIQUE INDEX ix_rehab_plan_baselines_plan_id ON rehab_plan_baselines USING btree (plan_id);'),
    ('rehab_plan_generation_meta', 'CREATE UNIQUE INDEX ix_rehab_plan_generation_meta_plan_id ON rehab_plan_generation_meta USING btree (plan_id);'),
    ('rehab_plan_governance', 'CREATE UNIQUE INDEX ix_rehab_plan_governance_plan_id ON rehab_plan_governance USING btree (plan_id);'),
    ('rehab_plan_lifecycle', 'CREATE UNIQUE INDEX ix_rehab_plan_lifecycle_plan_id ON rehab_plan_lifecycle USING btree (plan_id);'),
    ('rehab_plan_safety_audit', 'CREATE UNIQUE INDEX ix_rehab_plan_safety_audit_plan_id ON rehab_plan_safety_audit USING btree (plan_id);'),
    ('rehab_plan_approvals', 'ALTER TABLE ONLY rehab_plan_approvals\n    ADD CONSTRAINT rehab_plan_approvals_approved_by_id_fkey FOREIGN KEY (approved_by_id) REFERENCES users(id) ON DELETE SET NULL;'),
    ('rehab_plan_approvals', 'ALTER TABLE ONLY rehab_plan_approvals\n    ADD CONSTRAINT rehab_plan_approvals_plan_id_fkey FOREIGN KEY (plan_id) REFERENCES rehab_plans(id) ON DELETE CASCADE;'),
    ('rehab_plan_approvals', 'ALTER TABLE ONLY rehab_plan_approvals\n    ADD CONSTRAINT rehab_plan_approvals_reviewed_by_id_fkey FOREIGN KEY (reviewed_by_id) REFERENCES users(id) ON DELETE SET NULL;'),
    ('rehab_plan_baselines', 'ALTER TABLE ONLY rehab_plan_baselines\n    ADD CONSTRAINT rehab_plan_baselines_plan_id_fkey FOREIGN KEY (plan_id) REFERENCES rehab_plans(id) ON DELETE CASCADE;'),
    ('rehab_plan_generation_meta', 'ALTER TABLE ONLY rehab_plan_generation_meta\n    ADD CONSTRAINT rehab_plan_generation_meta_plan_id_fkey FOREIGN KEY (plan_id) REFERENCES rehab_plans(id) ON DELETE CASCADE;'),
    ('rehab_plan_governance', 'ALTER TABLE ONLY rehab_plan_governance\n    ADD CONSTRAINT rehab_plan_governance_plan_id_fkey FOREIGN KEY (plan_id) REFERENCES rehab_plans(id) ON DELETE CASCADE;'),
    ('rehab_plan_lifecycle', 'ALTER TABLE ONLY rehab_plan_lifecycle\n    ADD CONSTRAINT rehab_plan_lifecycle_plan_id_fkey FOREIGN KEY (plan_id) REFERENCES rehab_plans(id) ON DELETE CASCADE;'),
    ('rehab_plan_safety_audit', 'ALTER TABLE ONLY rehab_plan_safety_audit\n    ADD CONSTRAINT rehab_plan_safety_audit_plan_id_fkey FOREIGN KEY (plan_id) REFERENCES rehab_plans(id) ON DELETE CASCADE;'),
)


def downgrade() -> None:
    import sqlalchemy as _sa

    present = set(_sa.inspect(op.get_bind()).get_table_names())
    missing = {table for table, _ in _FROZEN_DDL if table not in present}
    for table, statement in _FROZEN_DDL:
        if table in missing:
            op.execute(statement)
    for _, _, statement in _FROZEN_COLUMNS:
        op.execute(statement)
