"""v1172: the dormant clinical-rule tables are dropped (E5-10).

Owner rule: no hardcoded clinical rules, thresholds, keyword lists, templates,
medication, diet or safety engines; only the exercise registry, its
four-language instructions and videos are deterministic data. These thirteen
tables are such rule stores. No engine module reads them (engine grep,
fin-E5 2026-10-04); twelve held 0 rows live and `condition_precautions` held
107 seeded rows (v094 and siblings, e.g. heart-rate ceilings per condition).
Kept with live ORM models, any future reader would re-arm them.

Upgrade drops the tables with their contents. Downgrade recreates the EMPTY
schema only, by design: restoring the seeded rule rows would put hardcoded
clinical rules back (precedent: v1153, whose downgrade restores nothing).

`safety_rules` is not dropped: the host's admin_registry endpoint
(myrehab-backend app/api/endpoints/admin_registry.py:16, 218-247) still reads
and writes it; it needs a host change first. `mesh_mapping_cache` is not a
rule table and the host seed writes it.

Revision ID: v1172_drop_dormant_clinical_rule_tables
Revises: v1171_deactivation_guard_reads_plan_exercises
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = "v1172_drop_dormant_clinical_rule_tables"
down_revision = "v1171_deactivation_guard_reads_plan_exercises"
branch_labels = None
depends_on = None

DROPPED_TABLES = (
    "advisory_templates",
    "comorbidity_priorities",
    "comorbidity_synergy_rules",
    "condition_data_rules",
    "condition_precautions",
    "contradiction_rules",
    "generation_configs",
    "guideline_versions",
    "non_rehab_icd_patterns",
    "pharmacogenomic_rules",
    "routing_trigger_rules",
    "session_templates",
    "stop_rules",
)


def upgrade() -> None:
    present = set(inspect(op.get_bind()).get_table_names())
    for table in DROPPED_TABLES:
        if table in present:
            op.drop_table(table)


# The exact DDL of the dropped tables as `alembic upgrade v1171_deactivation_guard_reads_plan_exercises` leaves them on
# PostgreSQL 16 (pg_dump, frozen 2026-10-05). The downgrade rebuilt them from the deleted ORM models, which lost five unique constraints and named indexes differently (E5 per-revision downgrade audit). Still the EMPTY schema only: restoring the seeded rule rows would put hardcoded clinical rules back. The schema is restored; the
# dropped rows are not.
_FROZEN_DDL = (
    ('advisory_templates', 'CREATE TABLE advisory_templates (\n    id integer NOT NULL,\n    advisory_type character varying(50) NOT NULL,\n    condition_pattern json,\n    template_en character varying(2000),\n    template_ru character varying(2000),\n    template_uz character varying(2000),\n    specialist_type character varying(100),\n    assessments json,\n    reassessment_criteria_en character varying(1000),\n    reassessment_criteria_ru character varying(1000),\n    reassessment_criteria_uz character varying(1000),\n    is_active boolean,\n    created_at timestamp with time zone DEFAULT now()\n);'),
    ('advisory_templates', 'CREATE SEQUENCE advisory_templates_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('advisory_templates', 'ALTER SEQUENCE advisory_templates_id_seq OWNED BY advisory_templates.id;'),
    ('comorbidity_priorities', 'CREATE TABLE comorbidity_priorities (\n    id integer NOT NULL,\n    condition_category character varying(50) NOT NULL,\n    priority_weight integer,\n    is_active boolean,\n    created_at timestamp with time zone DEFAULT now()\n);'),
    ('comorbidity_priorities', 'CREATE SEQUENCE comorbidity_priorities_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('comorbidity_priorities', 'ALTER SEQUENCE comorbidity_priorities_id_seq OWNED BY comorbidity_priorities.id;'),
    ('comorbidity_synergy_rules', 'CREATE TABLE comorbidity_synergy_rules (\n    id integer NOT NULL,\n    condition_a_icd10 character varying(10) NOT NULL,\n    condition_b_icd10 character varying(10) NOT NULL,\n    condition_c_icd10 character varying(10),\n    synergy_effect text NOT NULL,\n    additional_restrictions text NOT NULL,\n    excluded_exercise_tags character varying[],\n    required_exercise_tags character varying[],\n    max_session_minutes integer,\n    max_rpe integer,\n    evidence_source character varying(255),\n    version integer DEFAULT 1,\n    is_active boolean DEFAULT true\n);'),
    ('comorbidity_synergy_rules', 'CREATE SEQUENCE comorbidity_synergy_rules_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('comorbidity_synergy_rules', 'ALTER SEQUENCE comorbidity_synergy_rules_id_seq OWNED BY comorbidity_synergy_rules.id;'),
    ('condition_data_rules', 'CREATE TABLE condition_data_rules (\n    id integer NOT NULL,\n    condition_key character varying(50) NOT NULL,\n    field_path character varying(100) NOT NULL,\n    display_name character varying(100),\n    priority character varying(20),\n    clinical_rationale character varying(500),\n    doctor_action_en character varying(300),\n    doctor_action_ru character varying(300),\n    doctor_action_uz character varying(300),\n    guideline_source character varying(200),\n    is_active boolean,\n    created_at timestamp with time zone DEFAULT now(),\n    updated_at timestamp with time zone DEFAULT now()\n);'),
    ('condition_data_rules', 'CREATE SEQUENCE condition_data_rules_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('condition_data_rules', 'ALTER SEQUENCE condition_data_rules_id_seq OWNED BY condition_data_rules.id;'),
    ('condition_precautions', 'CREATE TABLE condition_precautions (\n    id integer NOT NULL,\n    condition_code character varying(100) NOT NULL,\n    condition_name character varying(200) NOT NULL,\n    general_precautions text,\n    exercise_guidelines text,\n    evidence_source character varying(500),\n    created_at timestamp with time zone DEFAULT now(),\n    updated_at timestamp with time zone DEFAULT now()\n);'),
    ('condition_precautions', "COMMENT ON COLUMN condition_precautions.general_precautions IS 'General precautions for this condition';"),
    ('condition_precautions', "COMMENT ON COLUMN condition_precautions.exercise_guidelines IS 'General exercise guidelines for condition';"),
    ('condition_precautions', 'CREATE SEQUENCE condition_precautions_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('condition_precautions', 'ALTER SEQUENCE condition_precautions_id_seq OWNED BY condition_precautions.id;'),
    ('contradiction_rules', "CREATE TABLE contradiction_rules (\n    id uuid NOT NULL,\n    exercise_a_pattern character varying(100) NOT NULL,\n    exercise_b_pattern character varying(100) NOT NULL,\n    match_type character varying(20) DEFAULT 'tag'::character varying NOT NULL,\n    contradiction_type character varying(30) NOT NULL,\n    severity character varying(10) NOT NULL,\n    rationale text NOT NULL,\n    risk_description text NOT NULL,\n    resolution_strategy character varying(30) DEFAULT 'remove_one'::character varying NOT NULL,\n    preferred_exercise character varying(10),\n    separation_hours integer,\n    applies_to_specialties text,\n    applies_to_phases text,\n    condition_context character varying(100),\n    evidence_source text NOT NULL,\n    evidence_level character varying(1) DEFAULT 'B'::character varying,\n    is_active boolean DEFAULT true,\n    version integer DEFAULT 1,\n    created_at timestamp with time zone DEFAULT now(),\n    updated_at timestamp with time zone DEFAULT now()\n);"),
    ('generation_configs', 'CREATE TABLE generation_configs (\n    id integer NOT NULL,\n    specialty character varying(50) NOT NULL,\n    temperature double precision NOT NULL,\n    max_tokens integer NOT NULL,\n    require_evidence boolean NOT NULL,\n    is_active boolean NOT NULL,\n    created_at timestamp with time zone DEFAULT now()\n);'),
    ('generation_configs', 'CREATE SEQUENCE generation_configs_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('generation_configs', 'ALTER SEQUENCE generation_configs_id_seq OWNED BY generation_configs.id;'),
    ('guideline_versions', 'CREATE TABLE guideline_versions (\n    id integer NOT NULL,\n    guideline_id character varying(50) NOT NULL,\n    society character varying(200),\n    seed_version character varying(50),\n    prompt_version character varying(50),\n    full_citation character varying(1000),\n    pmid character varying(20),\n    doi character varying(100),\n    last_verified date,\n    is_active boolean,\n    created_at timestamp with time zone DEFAULT now(),\n    updated_at timestamp with time zone DEFAULT now()\n);'),
    ('guideline_versions', 'CREATE SEQUENCE guideline_versions_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('guideline_versions', 'ALTER SEQUENCE guideline_versions_id_seq OWNED BY guideline_versions.id;'),
    ('non_rehab_icd_patterns', 'CREATE TABLE non_rehab_icd_patterns (\n    id integer NOT NULL,\n    icd_prefix character varying(10) NOT NULL,\n    exclusion_keywords json,\n    reason_en character varying(500) NOT NULL,\n    reason_ru character varying(500) NOT NULL,\n    reason_uz character varying(500) NOT NULL,\n    guidance_en character varying(500) NOT NULL,\n    guidance_ru character varying(500) NOT NULL,\n    guidance_uz character varying(500) NOT NULL,\n    is_active boolean,\n    created_at timestamp with time zone DEFAULT now(),\n    updated_at timestamp with time zone DEFAULT now()\n);'),
    ('non_rehab_icd_patterns', 'CREATE SEQUENCE non_rehab_icd_patterns_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('non_rehab_icd_patterns', 'ALTER SEQUENCE non_rehab_icd_patterns_id_seq OWNED BY non_rehab_icd_patterns.id;'),
    ('pharmacogenomic_rules', 'CREATE TABLE pharmacogenomic_rules (\n    id integer NOT NULL,\n    gene character varying(30) NOT NULL,\n    gene_variant character varying(50) NOT NULL,\n    drug_atc_code character varying(10) NOT NULL,\n    drug_name character varying(100) NOT NULL,\n    risk_level character varying(20) NOT NULL,\n    interaction_type character varying(30) NOT NULL,\n    clinical_consequence text NOT NULL,\n    recommendation_if_known text NOT NULL,\n    recommendation_if_unknown text NOT NULL,\n    exercise_impact text,\n    dose_adjustment character varying(100),\n    alternative_drugs character varying[],\n    cpic_guideline_id character varying(50),\n    evidence_source text NOT NULL,\n    evidence_tier integer,\n    populations_at_risk character varying[],\n    is_active boolean\n);'),
    ('pharmacogenomic_rules', 'CREATE SEQUENCE pharmacogenomic_rules_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('pharmacogenomic_rules', 'ALTER SEQUENCE pharmacogenomic_rules_id_seq OWNED BY pharmacogenomic_rules.id;'),
    ('routing_trigger_rules', 'CREATE TABLE routing_trigger_rules (\n    id integer NOT NULL,\n    verdict character varying(30) NOT NULL,\n    keyword_patterns json NOT NULL,\n    required_documentation json,\n    reason_en character varying(500) NOT NULL,\n    reason_ru character varying(500) NOT NULL,\n    reason_uz character varying(500) NOT NULL,\n    is_active boolean,\n    created_at timestamp with time zone DEFAULT now(),\n    updated_at timestamp with time zone DEFAULT now()\n);'),
    ('routing_trigger_rules', 'CREATE SEQUENCE routing_trigger_rules_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('routing_trigger_rules', 'ALTER SEQUENCE routing_trigger_rules_id_seq OWNED BY routing_trigger_rules.id;'),
    ('session_templates', 'CREATE TABLE session_templates (\n    id integer NOT NULL,\n    specialty character varying(50) NOT NULL,\n    phase character varying(30) NOT NULL,\n    warmup_minutes integer DEFAULT 5 NOT NULL,\n    main_minutes integer DEFAULT 20 NOT NULL,\n    cooldown_minutes integer DEFAULT 5 NOT NULL,\n    education_minutes integer DEFAULT 5 NOT NULL,\n    max_exercises_in_main integer DEFAULT 6,\n    rest_between_exercises_sec integer DEFAULT 60,\n    sessions_per_week_min integer DEFAULT 3,\n    sessions_per_week_max integer DEFAULT 5,\n    preferred_time_of_day character varying(20),\n    notes text,\n    version integer DEFAULT 1,\n    is_active boolean DEFAULT true\n);'),
    ('session_templates', 'CREATE SEQUENCE session_templates_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('session_templates', 'ALTER SEQUENCE session_templates_id_seq OWNED BY session_templates.id;'),
    ('stop_rules', 'CREATE TABLE stop_rules (\n    id integer NOT NULL,\n    rule_code character varying(20) NOT NULL,\n    applies_to_exercise_tags character varying[],\n    applies_to_conditions character varying[],\n    severity character varying(10) NOT NULL,\n    trigger_description_en text NOT NULL,\n    trigger_description_ru text,\n    trigger_description_uz text,\n    patient_instruction_en text NOT NULL,\n    patient_instruction_ru text,\n    patient_instruction_uz text,\n    caregiver_instruction_en text,\n    caregiver_instruction_ru text,\n    caregiver_instruction_uz text,\n    emergency_number character varying(20),\n    auto_notify_doctor boolean DEFAULT false,\n    auto_pause_plan boolean DEFAULT false,\n    evidence_source character varying(255),\n    version integer DEFAULT 1,\n    is_active boolean DEFAULT true\n);'),
    ('stop_rules', 'CREATE SEQUENCE stop_rules_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('stop_rules', 'ALTER SEQUENCE stop_rules_id_seq OWNED BY stop_rules.id;'),
    ('advisory_templates', "ALTER TABLE ONLY advisory_templates ALTER COLUMN id SET DEFAULT nextval('advisory_templates_id_seq'::regclass);"),
    ('comorbidity_priorities', "ALTER TABLE ONLY comorbidity_priorities ALTER COLUMN id SET DEFAULT nextval('comorbidity_priorities_id_seq'::regclass);"),
    ('comorbidity_synergy_rules', "ALTER TABLE ONLY comorbidity_synergy_rules ALTER COLUMN id SET DEFAULT nextval('comorbidity_synergy_rules_id_seq'::regclass);"),
    ('condition_data_rules', "ALTER TABLE ONLY condition_data_rules ALTER COLUMN id SET DEFAULT nextval('condition_data_rules_id_seq'::regclass);"),
    ('condition_precautions', "ALTER TABLE ONLY condition_precautions ALTER COLUMN id SET DEFAULT nextval('condition_precautions_id_seq'::regclass);"),
    ('generation_configs', "ALTER TABLE ONLY generation_configs ALTER COLUMN id SET DEFAULT nextval('generation_configs_id_seq'::regclass);"),
    ('guideline_versions', "ALTER TABLE ONLY guideline_versions ALTER COLUMN id SET DEFAULT nextval('guideline_versions_id_seq'::regclass);"),
    ('non_rehab_icd_patterns', "ALTER TABLE ONLY non_rehab_icd_patterns ALTER COLUMN id SET DEFAULT nextval('non_rehab_icd_patterns_id_seq'::regclass);"),
    ('pharmacogenomic_rules', "ALTER TABLE ONLY pharmacogenomic_rules ALTER COLUMN id SET DEFAULT nextval('pharmacogenomic_rules_id_seq'::regclass);"),
    ('routing_trigger_rules', "ALTER TABLE ONLY routing_trigger_rules ALTER COLUMN id SET DEFAULT nextval('routing_trigger_rules_id_seq'::regclass);"),
    ('session_templates', "ALTER TABLE ONLY session_templates ALTER COLUMN id SET DEFAULT nextval('session_templates_id_seq'::regclass);"),
    ('stop_rules', "ALTER TABLE ONLY stop_rules ALTER COLUMN id SET DEFAULT nextval('stop_rules_id_seq'::regclass);"),
    ('advisory_templates', 'ALTER TABLE ONLY advisory_templates\n    ADD CONSTRAINT advisory_templates_pkey PRIMARY KEY (id);'),
    ('comorbidity_priorities', 'ALTER TABLE ONLY comorbidity_priorities\n    ADD CONSTRAINT comorbidity_priorities_condition_category_key UNIQUE (condition_category);'),
    ('comorbidity_priorities', 'ALTER TABLE ONLY comorbidity_priorities\n    ADD CONSTRAINT comorbidity_priorities_pkey PRIMARY KEY (id);'),
    ('comorbidity_synergy_rules', 'ALTER TABLE ONLY comorbidity_synergy_rules\n    ADD CONSTRAINT comorbidity_synergy_rules_pkey PRIMARY KEY (id);'),
    ('condition_data_rules', 'ALTER TABLE ONLY condition_data_rules\n    ADD CONSTRAINT condition_data_rules_pkey PRIMARY KEY (id);'),
    ('condition_precautions', 'ALTER TABLE ONLY condition_precautions\n    ADD CONSTRAINT condition_precautions_pkey PRIMARY KEY (id);'),
    ('contradiction_rules', 'ALTER TABLE ONLY contradiction_rules\n    ADD CONSTRAINT contradiction_rules_pkey PRIMARY KEY (id);'),
    ('generation_configs', 'ALTER TABLE ONLY generation_configs\n    ADD CONSTRAINT generation_configs_pkey PRIMARY KEY (id);'),
    ('guideline_versions', 'ALTER TABLE ONLY guideline_versions\n    ADD CONSTRAINT guideline_versions_guideline_id_key UNIQUE (guideline_id);'),
    ('guideline_versions', 'ALTER TABLE ONLY guideline_versions\n    ADD CONSTRAINT guideline_versions_pkey PRIMARY KEY (id);'),
    ('non_rehab_icd_patterns', 'ALTER TABLE ONLY non_rehab_icd_patterns\n    ADD CONSTRAINT non_rehab_icd_patterns_icd_prefix_key UNIQUE (icd_prefix);'),
    ('non_rehab_icd_patterns', 'ALTER TABLE ONLY non_rehab_icd_patterns\n    ADD CONSTRAINT non_rehab_icd_patterns_pkey PRIMARY KEY (id);'),
    ('pharmacogenomic_rules', 'ALTER TABLE ONLY pharmacogenomic_rules\n    ADD CONSTRAINT pharmacogenomic_rules_pkey PRIMARY KEY (id);'),
    ('routing_trigger_rules', 'ALTER TABLE ONLY routing_trigger_rules\n    ADD CONSTRAINT routing_trigger_rules_pkey PRIMARY KEY (id);'),
    ('session_templates', 'ALTER TABLE ONLY session_templates\n    ADD CONSTRAINT session_templates_pkey PRIMARY KEY (id);'),
    ('stop_rules', 'ALTER TABLE ONLY stop_rules\n    ADD CONSTRAINT stop_rules_pkey PRIMARY KEY (id);'),
    ('stop_rules', 'ALTER TABLE ONLY stop_rules\n    ADD CONSTRAINT stop_rules_rule_code_key UNIQUE (rule_code);'),
    ('session_templates', 'ALTER TABLE ONLY session_templates\n    ADD CONSTRAINT uq_session_template UNIQUE (specialty, phase);'),
    ('condition_precautions', 'CREATE UNIQUE INDEX ix_condition_precautions_condition_code ON condition_precautions USING btree (condition_code);'),
    ('condition_precautions', 'CREATE INDEX ix_condition_precautions_id ON condition_precautions USING btree (id);'),
    ('contradiction_rules', 'CREATE UNIQUE INDEX ix_contradiction_pair ON contradiction_rules USING btree (exercise_a_pattern, exercise_b_pattern);'),
    ('contradiction_rules', 'CREATE INDEX ix_contradiction_severity ON contradiction_rules USING btree (severity);'),
    ('generation_configs', 'CREATE INDEX ix_generation_configs_id ON generation_configs USING btree (id);'),
    ('generation_configs', 'CREATE UNIQUE INDEX ix_generation_configs_specialty ON generation_configs USING btree (specialty);'),
    ('pharmacogenomic_rules', 'CREATE INDEX ix_pharmacogenomic_rules_drug_atc_code ON pharmacogenomic_rules USING btree (drug_atc_code);'),
    ('pharmacogenomic_rules', 'CREATE INDEX ix_pharmacogenomic_rules_gene ON pharmacogenomic_rules USING btree (gene);'),
    ('pharmacogenomic_rules', 'CREATE INDEX ix_pharmacogenomic_rules_id ON pharmacogenomic_rules USING btree (id);'),
)


def downgrade() -> None:
    import sqlalchemy as _sa

    present = set(_sa.inspect(op.get_bind()).get_table_names())
    missing = {table for table, _ in _FROZEN_DDL if table not in present}
    for table, statement in _FROZEN_DDL:
        if table in missing:
            op.execute(statement)
