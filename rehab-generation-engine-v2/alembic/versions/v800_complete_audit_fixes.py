"""v800: Complete audit fixes — 10 new tables, 7 orphan drops

Revision ID: v800_complete_audit_fixes
Revises: v711_add_video_status
Create Date: 2026-03-16
"""
from alembic import op
import sqlalchemy as sa

revision = "v800_complete_audit_fixes"
down_revision = "v711_add_video_status"
branch_labels = None
depends_on = None


def upgrade() -> None:
    new_tables = {
        "non_rehab_icd_patterns": [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("icd_prefix", sa.String(10), nullable=False, unique=True),
            sa.Column("exclusion_keywords", sa.JSON(), nullable=True),
            sa.Column("reason_en", sa.String(500), nullable=False),
            sa.Column("reason_ru", sa.String(500), nullable=False),
            sa.Column("reason_uz", sa.String(500), nullable=False),
            sa.Column("guidance_en", sa.String(500), nullable=False),
            sa.Column("guidance_ru", sa.String(500), nullable=False),
            sa.Column("guidance_uz", sa.String(500), nullable=False),
            sa.Column("is_active", sa.Boolean(), default=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        ],
        "routing_trigger_rules": [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("verdict", sa.String(30), nullable=False),
            sa.Column("keyword_patterns", sa.JSON(), nullable=False),
            sa.Column("required_documentation", sa.JSON(), nullable=True),
            sa.Column("reason_en", sa.String(500), nullable=False),
            sa.Column("reason_ru", sa.String(500), nullable=False),
            sa.Column("reason_uz", sa.String(500), nullable=False),
            sa.Column("is_active", sa.Boolean(), default=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        ],
        "safe_fallback_shells": [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("specialty", sa.String(50), nullable=False, unique=True),
            sa.Column("short_term_goals_en", sa.JSON()),
            sa.Column("short_term_goals_ru", sa.JSON()),
            sa.Column("short_term_goals_uz", sa.JSON()),
            sa.Column("long_term_goals_en", sa.JSON()),
            sa.Column("long_term_goals_ru", sa.JSON()),
            sa.Column("long_term_goals_uz", sa.JSON()),
            sa.Column("phase_focus_en", sa.String(500)),
            sa.Column("phase_focus_ru", sa.String(500)),
            sa.Column("phase_focus_uz", sa.String(500)),
            sa.Column("precautions_en", sa.String(1000)),
            sa.Column("precautions_ru", sa.String(1000)),
            sa.Column("precautions_uz", sa.String(1000)),
            sa.Column("red_flags_en", sa.JSON()),
            sa.Column("red_flags_ru", sa.JSON()),
            sa.Column("red_flags_uz", sa.JSON()),
            sa.Column("is_active", sa.Boolean(), default=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        ],
        "advisory_templates": [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("advisory_type", sa.String(50), nullable=False),
            sa.Column("condition_pattern", sa.JSON()),
            sa.Column("template_en", sa.String(2000)),
            sa.Column("template_ru", sa.String(2000)),
            sa.Column("template_uz", sa.String(2000)),
            sa.Column("specialist_type", sa.String(100)),
            sa.Column("assessments", sa.JSON()),
            sa.Column("reassessment_criteria_en", sa.String(1000)),
            sa.Column("reassessment_criteria_ru", sa.String(1000)),
            sa.Column("reassessment_criteria_uz", sa.String(1000)),
            sa.Column("is_active", sa.Boolean(), default=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        ],
        "condition_data_rules": [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("condition_key", sa.String(50), nullable=False),
            sa.Column("field_path", sa.String(100), nullable=False),
            sa.Column("display_name", sa.String(100)),
            sa.Column("priority", sa.String(20), default="IMPORTANT"),
            sa.Column("clinical_rationale", sa.String(500)),
            sa.Column("doctor_action_en", sa.String(300)),
            sa.Column("doctor_action_ru", sa.String(300)),
            sa.Column("doctor_action_uz", sa.String(300)),
            sa.Column("guideline_source", sa.String(200)),
            sa.Column("is_active", sa.Boolean(), default=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        ],
        "guideline_versions": [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("guideline_id", sa.String(50), nullable=False, unique=True),
            sa.Column("society", sa.String(200)),
            sa.Column("seed_version", sa.String(50)),
            sa.Column("prompt_version", sa.String(50)),
            sa.Column("full_citation", sa.String(1000)),
            sa.Column("pmid", sa.String(20)),
            sa.Column("doi", sa.String(100)),
            sa.Column("last_verified", sa.Date()),
            sa.Column("is_active", sa.Boolean(), default=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        ],
        "diet_rules": [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("condition_key", sa.String(50), nullable=False, unique=True),
            sa.Column("diet_type_en", sa.String(200)),
            sa.Column("diet_type_ru", sa.String(200)),
            sa.Column("diet_type_uz", sa.String(200)),
            sa.Column("caloric_target_en", sa.String(200)),
            sa.Column("caloric_target_ru", sa.String(200)),
            sa.Column("caloric_target_uz", sa.String(200)),
            sa.Column("key_principles_en", sa.JSON()),
            sa.Column("key_principles_ru", sa.JSON()),
            sa.Column("key_principles_uz", sa.JSON()),
            sa.Column("restrictions_en", sa.JSON()),
            sa.Column("restrictions_ru", sa.JSON()),
            sa.Column("restrictions_uz", sa.JSON()),
            sa.Column("hydration", sa.String(200)),
            sa.Column("evidence", sa.String(500)),
            sa.Column("is_active", sa.Boolean(), default=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        ],
        "supplement_rules": [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("condition_key", sa.String(50), nullable=False, unique=True),
            sa.Column("supplements", sa.JSON()),
            sa.Column("disclaimer_en", sa.String(500)),
            sa.Column("disclaimer_ru", sa.String(500)),
            sa.Column("disclaimer_uz", sa.String(500)),
            sa.Column("is_active", sa.Boolean(), default=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        ],
        "generation_configs": [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("specialty", sa.String(50), nullable=False, unique=True),
            sa.Column("temperature", sa.Float(), default=0.4),
            sa.Column("max_tokens", sa.Integer(), default=8192),
            sa.Column("require_evidence", sa.Boolean(), default=True),
            sa.Column("is_active", sa.Boolean(), default=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        ],
        "comorbidity_priorities": [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("condition_category", sa.String(50), nullable=False, unique=True),
            sa.Column("priority_weight", sa.Integer(), default=5),
            sa.Column("is_active", sa.Boolean(), default=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        ],
    }

    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    for table_name, columns in new_tables.items():
        if table_name not in existing_tables:
            op.create_table(table_name, *columns)

    orphans = [
        "condition_society_map", "equity_metrics",
        "exercise_conditions", "icd10_keyword_map",
        "pilot_studies", "pilot_study_participants",
        "table_changelog", "valid_indications",
    ]
    for orphan in orphans:
        if orphan in existing_tables:
            op.execute(f"DROP TABLE {orphan} CASCADE")


# The exact DDL of the orphan tables the upgrade drops, as `alembic upgrade
# v711_add_video_status` leaves them on PostgreSQL 16 (pg_dump, frozen
# 2026-10-05). The downgrade did not restore them, so v707's downgrade dropped a
# table that did not exist and stopped `alembic downgrade base` (E5). The schema
# is restored; the dropped rows are not.
_FROZEN_DDL = (
    ('condition_society_map', 'CREATE TABLE condition_society_map (\n    id integer NOT NULL,\n    condition_code character varying(100) NOT NULL,\n    society_code character varying(50) NOT NULL,\n    is_primary boolean DEFAULT false,\n    created_at timestamp with time zone DEFAULT now()\n);'),
    ('condition_society_map', 'CREATE SEQUENCE condition_society_map_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('condition_society_map', 'ALTER SEQUENCE condition_society_map_id_seq OWNED BY condition_society_map.id;'),
    ('equity_metrics', 'CREATE TABLE equity_metrics (\n    id integer NOT NULL,\n    date date NOT NULL,\n    period_type character varying(20),\n    region_code character varying(50),\n    region_type character varying(20),\n    total_patients integer,\n    active_patients integer,\n    new_registrations integer,\n    rural_patients integer,\n    urban_patients integer,\n    male_patients integer,\n    female_patients integer,\n    online_patients integer,\n    offline_patients integer,\n    uzbek_patients integer,\n    russian_patients integer,\n    age_18_30 integer,\n    age_31_50 integer,\n    age_51_65 integer,\n    age_65_plus integer,\n    plan_completion_rate_rural double precision,\n    plan_completion_rate_urban double precision,\n    plan_completion_rate_male double precision,\n    plan_completion_rate_female double precision,\n    pain_reduction_rural double precision,\n    pain_reduction_urban double precision,\n    tug_improvement_rural double precision,\n    tug_improvement_urban double precision,\n    avg_time_to_first_session_rural double precision,\n    avg_time_to_first_session_urban double precision,\n    dropout_rate_rural double precision,\n    dropout_rate_urban double precision,\n    adverse_events_rural integer,\n    adverse_events_urban integer,\n    flare_rate_rural double precision,\n    flare_rate_urban double precision,\n    estimated_hospital_days_saved integer,\n    estimated_specialist_consults_saved integer,\n    cost_per_recovered_patient double precision,\n    detailed_breakdown json,\n    created_at timestamp with time zone DEFAULT now(),\n    updated_at timestamp with time zone DEFAULT now()\n);'),
    ('equity_metrics', 'CREATE SEQUENCE equity_metrics_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('equity_metrics', 'ALTER SEQUENCE equity_metrics_id_seq OWNED BY equity_metrics.id;'),
    ('exercise_conditions', 'CREATE TABLE exercise_conditions (\n    id integer NOT NULL,\n    exercise_id character varying(100) NOT NULL,\n    condition_code character varying(100) NOT NULL,\n    condition_name character varying(200),\n    is_primary boolean,\n    evidence_level character varying(10),\n    precautions text,\n    contraindicated boolean,\n    created_at timestamp with time zone DEFAULT now()\n);'),
    ('exercise_conditions', "COMMENT ON COLUMN exercise_conditions.exercise_id IS 'Canonical exercise ID from registry';"),
    ('exercise_conditions', "COMMENT ON COLUMN exercise_conditions.condition_code IS 'Condition code (e.g., stroke_ischemic, parkinson)';"),
    ('exercise_conditions', "COMMENT ON COLUMN exercise_conditions.condition_name IS 'Human-readable condition name';"),
    ('exercise_conditions', "COMMENT ON COLUMN exercise_conditions.is_primary IS 'True if this is a primary indication';"),
    ('exercise_conditions', "COMMENT ON COLUMN exercise_conditions.evidence_level IS 'Evidence level for this specific condition';"),
    ('exercise_conditions', "COMMENT ON COLUMN exercise_conditions.precautions IS 'Condition-specific precautions';"),
    ('exercise_conditions', "COMMENT ON COLUMN exercise_conditions.contraindicated IS 'True if contraindicated for this condition';"),
    ('exercise_conditions', 'CREATE SEQUENCE exercise_conditions_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('exercise_conditions', 'ALTER SEQUENCE exercise_conditions_id_seq OWNED BY exercise_conditions.id;'),
    ('icd10_keyword_map', 'CREATE TABLE icd10_keyword_map (\n    id integer NOT NULL,\n    keyword character varying(255) NOT NULL,\n    icd10_code character varying(10) NOT NULL,\n    display_en character varying(255),\n    display_ru character varying(255),\n    display_uz character varying(255),\n    language character varying(5),\n    is_active boolean,\n    source character varying(50),\n    created_at timestamp with time zone DEFAULT now()\n);'),
    ('icd10_keyword_map', 'CREATE SEQUENCE icd10_keyword_map_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('icd10_keyword_map', 'ALTER SEQUENCE icd10_keyword_map_id_seq OWNED BY icd10_keyword_map.id;'),
    ('pilot_studies', 'CREATE TABLE pilot_studies (\n    id integer NOT NULL,\n    pilot_id character varying(100) NOT NULL,\n    name character varying(255) NOT NULL,\n    description text,\n    study_type character varying(50),\n    cohorts json,\n    target_enrollment integer,\n    current_enrollment integer,\n    start_date timestamp with time zone,\n    end_date timestamp with time zone,\n    status character varying(30),\n    principal_investigator character varying(200),\n    ethics_approval_id character varying(100),\n    ethics_approval_date timestamp with time zone,\n    sponsor character varying(200),\n    protocol_ids json,\n    inclusion_criteria json,\n    exclusion_criteria json,\n    primary_outcomes json,\n    secondary_outcomes json,\n    data_collection_strictness character varying(20),\n    required_assessments json,\n    created_at timestamp with time zone DEFAULT now(),\n    updated_at timestamp with time zone DEFAULT now()\n);'),
    ('pilot_studies', 'CREATE SEQUENCE pilot_studies_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('pilot_studies', 'ALTER SEQUENCE pilot_studies_id_seq OWNED BY pilot_studies.id;'),
    ('pilot_study_participants', 'CREATE TABLE pilot_study_participants (\n    id integer NOT NULL,\n    study_id integer NOT NULL,\n    patient_id integer NOT NULL,\n    enrolled_at timestamp with time zone DEFAULT now(),\n    status character varying(20),\n    withdrawal_reason text,\n    completed_at timestamp with time zone\n);'),
    ('pilot_study_participants', 'CREATE SEQUENCE pilot_study_participants_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('pilot_study_participants', 'ALTER SEQUENCE pilot_study_participants_id_seq OWNED BY pilot_study_participants.id;'),
    ('table_changelog', "CREATE TABLE table_changelog (\n    id integer NOT NULL,\n    table_name character varying(50) NOT NULL,\n    record_id integer NOT NULL,\n    field_changed character varying(100) NOT NULL,\n    old_value text,\n    new_value text,\n    change_reason text NOT NULL,\n    changed_by character varying(100) NOT NULL,\n    approved_by character varying(100),\n    approval_status character varying(20) DEFAULT 'PENDING'::character varying,\n    effective_at timestamp with time zone,\n    changed_at timestamp with time zone DEFAULT now()\n);"),
    ('table_changelog', 'CREATE SEQUENCE table_changelog_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('table_changelog', 'ALTER SEQUENCE table_changelog_id_seq OWNED BY table_changelog.id;'),
    ('valid_indications', "CREATE TABLE valid_indications (\n    id integer NOT NULL,\n    rxcui integer NOT NULL,\n    drug_name character varying(255),\n    relationship character varying(30) NOT NULL,\n    condition_mesh_id character varying(20),\n    condition_name character varying(255) NOT NULL,\n    condition_icd10_mapped character varying(10),\n    source character varying(50) DEFAULT 'MED-RT'::character varying,\n    source_version date,\n    ingested_at timestamp with time zone DEFAULT now()\n);"),
    ('valid_indications', 'CREATE SEQUENCE valid_indications_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('valid_indications', 'ALTER SEQUENCE valid_indications_id_seq OWNED BY valid_indications.id;'),
    ('condition_society_map', "ALTER TABLE ONLY condition_society_map ALTER COLUMN id SET DEFAULT nextval('condition_society_map_id_seq'::regclass);"),
    ('equity_metrics', "ALTER TABLE ONLY equity_metrics ALTER COLUMN id SET DEFAULT nextval('equity_metrics_id_seq'::regclass);"),
    ('exercise_conditions', "ALTER TABLE ONLY exercise_conditions ALTER COLUMN id SET DEFAULT nextval('exercise_conditions_id_seq'::regclass);"),
    ('icd10_keyword_map', "ALTER TABLE ONLY icd10_keyword_map ALTER COLUMN id SET DEFAULT nextval('icd10_keyword_map_id_seq'::regclass);"),
    ('pilot_studies', "ALTER TABLE ONLY pilot_studies ALTER COLUMN id SET DEFAULT nextval('pilot_studies_id_seq'::regclass);"),
    ('pilot_study_participants', "ALTER TABLE ONLY pilot_study_participants ALTER COLUMN id SET DEFAULT nextval('pilot_study_participants_id_seq'::regclass);"),
    ('table_changelog', "ALTER TABLE ONLY table_changelog ALTER COLUMN id SET DEFAULT nextval('table_changelog_id_seq'::regclass);"),
    ('valid_indications', "ALTER TABLE ONLY valid_indications ALTER COLUMN id SET DEFAULT nextval('valid_indications_id_seq'::regclass);"),
    ('condition_society_map', 'ALTER TABLE ONLY condition_society_map\n    ADD CONSTRAINT condition_society_map_pkey PRIMARY KEY (id);'),
    ('equity_metrics', 'ALTER TABLE ONLY equity_metrics\n    ADD CONSTRAINT equity_metrics_pkey PRIMARY KEY (id);'),
    ('exercise_conditions', 'ALTER TABLE ONLY exercise_conditions\n    ADD CONSTRAINT exercise_conditions_pkey PRIMARY KEY (id);'),
    ('icd10_keyword_map', 'ALTER TABLE ONLY icd10_keyword_map\n    ADD CONSTRAINT icd10_keyword_map_pkey PRIMARY KEY (id);'),
    ('pilot_studies', 'ALTER TABLE ONLY pilot_studies\n    ADD CONSTRAINT pilot_studies_pkey PRIMARY KEY (id);'),
    ('pilot_study_participants', 'ALTER TABLE ONLY pilot_study_participants\n    ADD CONSTRAINT pilot_study_participants_pkey PRIMARY KEY (id);'),
    ('table_changelog', 'ALTER TABLE ONLY table_changelog\n    ADD CONSTRAINT table_changelog_pkey PRIMARY KEY (id);'),
    ('exercise_conditions', 'ALTER TABLE ONLY exercise_conditions\n    ADD CONSTRAINT uq_exercise_condition UNIQUE (exercise_id, condition_code);'),
    ('pilot_study_participants', 'ALTER TABLE ONLY pilot_study_participants\n    ADD CONSTRAINT uq_study_patient UNIQUE (study_id, patient_id);'),
    ('valid_indications', 'ALTER TABLE ONLY valid_indications\n    ADD CONSTRAINT valid_indications_pkey PRIMARY KEY (id);'),
    ('table_changelog', 'CREATE INDEX idx_changelog_table ON table_changelog USING btree (table_name, record_id);'),
    ('valid_indications', 'CREATE INDEX idx_vi_icd10 ON valid_indications USING btree (condition_icd10_mapped);'),
    ('valid_indications', 'CREATE INDEX idx_vi_rxcui ON valid_indications USING btree (rxcui);'),
    ('condition_society_map', 'CREATE INDEX ix_csm_condition ON condition_society_map USING btree (condition_code);'),
    ('condition_society_map', 'CREATE INDEX ix_csm_society ON condition_society_map USING btree (society_code);'),
    ('equity_metrics', 'CREATE INDEX ix_equity_metrics_date ON equity_metrics USING btree (date);'),
    ('equity_metrics', 'CREATE INDEX ix_equity_metrics_id ON equity_metrics USING btree (id);'),
    ('equity_metrics', 'CREATE INDEX ix_equity_metrics_region_code ON equity_metrics USING btree (region_code);'),
    ('equity_metrics', 'CREATE INDEX ix_equity_metrics_region_type ON equity_metrics USING btree (region_type);'),
    ('exercise_conditions', 'CREATE INDEX ix_exercise_conditions_condition_code ON exercise_conditions USING btree (condition_code);'),
    ('exercise_conditions', 'CREATE INDEX ix_exercise_conditions_exercise_id ON exercise_conditions USING btree (exercise_id);'),
    ('exercise_conditions', 'CREATE INDEX ix_exercise_conditions_id ON exercise_conditions USING btree (id);'),
    ('exercise_conditions', 'CREATE INDEX ix_exercise_conditions_lookup ON exercise_conditions USING btree (condition_code, exercise_id, is_primary);'),
    ('icd10_keyword_map', 'CREATE INDEX ix_icd10_keyword_map_icd10_code ON icd10_keyword_map USING btree (icd10_code);'),
    ('icd10_keyword_map', 'CREATE INDEX ix_icd10_keyword_map_id ON icd10_keyword_map USING btree (id);'),
    ('icd10_keyword_map', 'CREATE UNIQUE INDEX ix_icd10_keyword_map_keyword ON icd10_keyword_map USING btree (keyword);'),
    ('pilot_studies', 'CREATE INDEX ix_pilot_studies_id ON pilot_studies USING btree (id);'),
    ('pilot_studies', 'CREATE UNIQUE INDEX ix_pilot_studies_pilot_id ON pilot_studies USING btree (pilot_id);'),
    ('pilot_studies', 'CREATE INDEX ix_pilot_studies_status ON pilot_studies USING btree (status);'),
    ('pilot_study_participants', 'ALTER TABLE ONLY pilot_study_participants\n    ADD CONSTRAINT pilot_study_participants_patient_id_fkey FOREIGN KEY (patient_id) REFERENCES patients(id) ON DELETE CASCADE;'),
    ('pilot_study_participants', 'ALTER TABLE ONLY pilot_study_participants\n    ADD CONSTRAINT pilot_study_participants_study_id_fkey FOREIGN KEY (study_id) REFERENCES pilot_studies(id) ON DELETE CASCADE;'),
)


def downgrade() -> None:
    new_table_names = [
        "non_rehab_icd_patterns", "routing_trigger_rules", "safe_fallback_shells",
        "advisory_templates", "condition_data_rules", "guideline_versions",
        "diet_rules", "supplement_rules", "generation_configs", "comorbidity_priorities",
    ]
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing = set(inspector.get_table_names())
    for t in new_table_names:
        if t in existing:
            op.drop_table(t)

    present = set(sa.inspect(conn).get_table_names())
    missing = {table for table, _ in _FROZEN_DDL if table not in present}
    for table, statement in _FROZEN_DDL:
        if table in missing:
            op.execute(statement)
