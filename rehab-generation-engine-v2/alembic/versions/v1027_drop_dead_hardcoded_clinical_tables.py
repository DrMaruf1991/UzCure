"""v1027: drop the 6 dead hardcoded-clinical tables

These six tables backed hardcoded per-condition / per-drug clinical-knowledge
models that were removed under the MyRehab universality mandate (only the
exercise registry may be hardcoded clinical content; every other clinical rule
is LLM- + evidence-derived per patient):

  * clinical_guidelines        (ClinicalGuideline -- per-condition guideline table)
  * clinical_safety_modifiers  (ClinicalSafetyModifier -- condition->restriction rules)
  * condition_phase_rules      (ConditionPhaseRule -- per-condition phase templates)
  * progression_rules          (ProgressionRule -- per-condition progression pathways)
  * local_foods                (LocalFood -- hardcoded diet + food-drug warnings)
  * supplement_catalogue       (SupplementCatalogue -- supplement-warning table)

The ORM models, seeds and APIs were deleted in the mandate-remediation commits,
but the CREATE-TABLE migrations remained, leaving these as ORM-less "migration-
only" tables. That is exactly the inverse table drift the schema-drift gate
freezes at zero, so it must be resolved by DROPPING the tables (they must not
exist), not by re-adding models. No ORM model maps them and nothing references
them (no incoming foreign keys -- verified), so the drop is safe and idempotent.

On a fresh database they are empty. In production they hold only the old
hardcoded seed rows, which are intentionally removed. Reversible only by restore
-- ensure a database backup exists before deploying (standard for a destructive
migration). downgrade() is a documented no-op (recreating the empty hardcoded
tables would restore no data and only reintroduce the drift), mirroring v1020.

Revision ID: v1027_drop_dead_hardcoded_clinical_tables
Revises: v1026_patient_medication_reconciliation
Create Date: 2026-07-10
"""

from __future__ import annotations

import logging

from alembic import op
from sqlalchemy import inspect

# revision identifiers, used by Alembic.
revision = "v1027_drop_dead_hardcoded_clinical_tables"
down_revision = "v1026_patient_medication_reconciliation"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

_DEAD_HARDCODED_CLINICAL_TABLES: list[str] = [
    "clinical_guidelines",
    "clinical_safety_modifiers",
    "condition_phase_rules",
    "progression_rules",
    "local_foods",
    "supplement_catalogue",
]


def upgrade() -> None:
    conn = op.get_bind()
    insp = inspect(conn)
    existing = set(insp.get_table_names())
    dropped = 0
    for table in _DEAD_HARDCODED_CLINICAL_TABLES:
        if table in existing:
            op.drop_table(table)
            dropped += 1
    logger.info("v1027: dropped %d dead hardcoded-clinical table(s)", dropped)


# The exact DDL of the dropped tables as `alembic upgrade v1026_patient_medication_reconciliation` leaves them on
# PostgreSQL 16 (pg_dump, frozen 2026-10-05). The downgrade was a no-op, so the revisions that created these tables could not drop them on their own downgrade (E5 no-op downgrades). Restoring the EMPTY schema puts no clinical rule back (precedent v1172). The schema is restored; the
# dropped rows are not.
_FROZEN_DDL = (
    ('clinical_guidelines', "CREATE TABLE clinical_guidelines (\n    id integer NOT NULL,\n    code character varying(100) NOT NULL,\n    name character varying(300) NOT NULL,\n    organization character varying(200) NOT NULL,\n    category character varying(100) NOT NULL,\n    parameters jsonb NOT NULL,\n    applicable_conditions jsonb,\n    applicable_populations jsonb,\n    source_reference character varying(500),\n    year_published integer,\n    evidence_level character varying(10),\n    is_active boolean DEFAULT true,\n    version character varying(20) DEFAULT '1.0'::character varying,\n    created_at timestamp with time zone DEFAULT now(),\n    updated_at timestamp with time zone DEFAULT now()\n);"),
    ('clinical_guidelines', 'CREATE SEQUENCE clinical_guidelines_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('clinical_guidelines', 'ALTER SEQUENCE clinical_guidelines_id_seq OWNED BY clinical_guidelines.id;'),
    ('clinical_safety_modifiers', 'CREATE TABLE clinical_safety_modifiers (\n    id integer NOT NULL,\n    modifier_code character varying(20) NOT NULL,\n    trigger_condition text NOT NULL,\n    restriction_type character varying(20) NOT NULL,\n    modification_rule text NOT NULL,\n    excluded_exercise_tags character varying[],\n    required_exercise_tags character varying[],\n    applies_to_phases character varying[],\n    evidence_source character varying(255),\n    evidence_tier integer DEFAULT 2,\n    version integer DEFAULT 1,\n    last_reviewed date,\n    reviewed_by character varying(100),\n    is_active boolean DEFAULT true\n);'),
    ('clinical_safety_modifiers', 'CREATE SEQUENCE clinical_safety_modifiers_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('clinical_safety_modifiers', 'ALTER SEQUENCE clinical_safety_modifiers_id_seq OWNED BY clinical_safety_modifiers.id;'),
    ('condition_phase_rules', 'CREATE TABLE condition_phase_rules (\n    id integer NOT NULL,\n    condition_icd10 character varying(10) NOT NULL,\n    condition_name character varying(255) NOT NULL,\n    procedure_code character varying(20),\n    phase_name character varying(30) NOT NULL,\n    phase_order integer NOT NULL,\n    days_from_onset_min integer NOT NULL,\n    days_from_onset_max integer,\n    entry_criteria json NOT NULL,\n    exit_criteria json NOT NULL,\n    auto_advance boolean DEFAULT false,\n    laterality_matters boolean DEFAULT false,\n    weight_bearing_status character varying(10),\n    surgeon_clearance_required boolean DEFAULT false,\n    custom_precautions text,\n    evidence_source character varying(255),\n    version integer DEFAULT 1,\n    is_active boolean DEFAULT true\n);'),
    ('condition_phase_rules', 'CREATE SEQUENCE condition_phase_rules_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('condition_phase_rules', 'ALTER SEQUENCE condition_phase_rules_id_seq OWNED BY condition_phase_rules.id;'),
    ('local_foods', 'CREATE TABLE local_foods (\n    id integer NOT NULL,\n    canonical_name_en character varying(200) NOT NULL,\n    name_ru character varying(200),\n    name_uz_cyrillic character varying(200),\n    name_uz_latin character varying(200),\n    aliases jsonb,\n    interacting_drug_classes jsonb,\n    interaction_severity character varying(20),\n    interaction_mechanism text,\n    vitamin_k_mcg double precision,\n    potassium_mg double precision,\n    sodium_mg double precision,\n    is_active boolean DEFAULT true NOT NULL,\n    created_at timestamp with time zone DEFAULT now(),\n    updated_at timestamp with time zone DEFAULT now(),\n    food_category character varying(50),\n    calories_kcal double precision,\n    protein_g double precision,\n    carbs_g double precision,\n    fat_g double precision,\n    fiber_g double precision,\n    phosphorus_mg double precision,\n    glycemic_index integer,\n    high_sodium boolean,\n    high_potassium boolean,\n    high_phosphorus boolean,\n    high_vitamin_k boolean,\n    high_glycemic boolean,\n    high_tyramine boolean,\n    contains_grapefruit boolean,\n    region character varying(50),\n    is_common_in_region boolean,\n    typical_serving_g double precision,\n    is_verified boolean,\n    verified_by character varying(100),\n    evidence_source character varying(300)\n);'),
    ('local_foods', 'CREATE SEQUENCE local_foods_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('local_foods', 'ALTER SEQUENCE local_foods_id_seq OWNED BY local_foods.id;'),
    ('progression_rules', 'CREATE TABLE progression_rules (\n    id integer NOT NULL,\n    condition_icd10 character varying(10) NOT NULL,\n    from_phase character varying(30) NOT NULL,\n    to_phase character varying(30) NOT NULL,\n    criteria json NOT NULL,\n    minimum_days_in_phase integer DEFAULT 7,\n    requires_doctor_approval boolean DEFAULT false,\n    regression_criteria json,\n    regression_action text,\n    plateau_detection json,\n    plateau_action text,\n    evidence_source character varying(255),\n    version integer DEFAULT 1,\n    is_active boolean DEFAULT true\n);'),
    ('progression_rules', 'CREATE SEQUENCE progression_rules_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('progression_rules', 'ALTER SEQUENCE progression_rules_id_seq OWNED BY progression_rules.id;'),
    ('supplement_catalogue', 'CREATE TABLE supplement_catalogue (\n    id integer NOT NULL,\n    canonical_name_en character varying(200) NOT NULL,\n    name_ru character varying(200),\n    name_uz character varying(200),\n    local_brand_names jsonb,\n    aliases jsonb,\n    interacting_drug_classes jsonb,\n    interaction_severity character varying(20),\n    interaction_mechanism text,\n    clinical_guidance_en text,\n    exercise_impact text,\n    evidence_source character varying(500),\n    is_active boolean DEFAULT true NOT NULL,\n    created_at timestamp with time zone DEFAULT now(),\n    updated_at timestamp with time zone DEFAULT now(),\n    supplement_type character varying(50),\n    active_compound character varying(200),\n    clinical_guidance_ru text,\n    rehab_indication text,\n    rehab_contraindication text,\n    evidence_level character varying(5),\n    is_common_in_cis boolean,\n    is_verified boolean\n);'),
    ('supplement_catalogue', 'CREATE SEQUENCE supplement_catalogue_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('supplement_catalogue', 'ALTER SEQUENCE supplement_catalogue_id_seq OWNED BY supplement_catalogue.id;'),
    ('clinical_guidelines', "ALTER TABLE ONLY clinical_guidelines ALTER COLUMN id SET DEFAULT nextval('clinical_guidelines_id_seq'::regclass);"),
    ('clinical_safety_modifiers', "ALTER TABLE ONLY clinical_safety_modifiers ALTER COLUMN id SET DEFAULT nextval('clinical_safety_modifiers_id_seq'::regclass);"),
    ('condition_phase_rules', "ALTER TABLE ONLY condition_phase_rules ALTER COLUMN id SET DEFAULT nextval('condition_phase_rules_id_seq'::regclass);"),
    ('local_foods', "ALTER TABLE ONLY local_foods ALTER COLUMN id SET DEFAULT nextval('local_foods_id_seq'::regclass);"),
    ('progression_rules', "ALTER TABLE ONLY progression_rules ALTER COLUMN id SET DEFAULT nextval('progression_rules_id_seq'::regclass);"),
    ('supplement_catalogue', "ALTER TABLE ONLY supplement_catalogue ALTER COLUMN id SET DEFAULT nextval('supplement_catalogue_id_seq'::regclass);"),
    ('clinical_guidelines', 'ALTER TABLE ONLY clinical_guidelines\n    ADD CONSTRAINT clinical_guidelines_code_key UNIQUE (code);'),
    ('clinical_guidelines', 'ALTER TABLE ONLY clinical_guidelines\n    ADD CONSTRAINT clinical_guidelines_pkey PRIMARY KEY (id);'),
    ('clinical_safety_modifiers', 'ALTER TABLE ONLY clinical_safety_modifiers\n    ADD CONSTRAINT clinical_safety_modifiers_modifier_code_key UNIQUE (modifier_code);'),
    ('clinical_safety_modifiers', 'ALTER TABLE ONLY clinical_safety_modifiers\n    ADD CONSTRAINT clinical_safety_modifiers_pkey PRIMARY KEY (id);'),
    ('condition_phase_rules', 'ALTER TABLE ONLY condition_phase_rules\n    ADD CONSTRAINT condition_phase_rules_pkey PRIMARY KEY (id);'),
    ('local_foods', 'ALTER TABLE ONLY local_foods\n    ADD CONSTRAINT local_foods_pkey PRIMARY KEY (id);'),
    ('progression_rules', 'ALTER TABLE ONLY progression_rules\n    ADD CONSTRAINT progression_rules_pkey PRIMARY KEY (id);'),
    ('supplement_catalogue', 'ALTER TABLE ONLY supplement_catalogue\n    ADD CONSTRAINT supplement_catalogue_pkey PRIMARY KEY (id);'),
    ('condition_phase_rules', 'ALTER TABLE ONLY condition_phase_rules\n    ADD CONSTRAINT uq_condition_phase UNIQUE (condition_icd10, procedure_code, phase_name);'),
    ('clinical_guidelines', 'CREATE INDEX ix_clinical_guidelines_code ON clinical_guidelines USING btree (code);'),
    ('clinical_guidelines', 'CREATE INDEX ix_clinical_guidelines_org ON clinical_guidelines USING btree (organization);'),
    ('local_foods', 'CREATE INDEX ix_local_foods_canonical_name_en ON local_foods USING btree (canonical_name_en);'),
    ('local_foods', 'CREATE INDEX ix_local_foods_name_ru ON local_foods USING btree (name_ru);'),
    ('local_foods', 'CREATE INDEX ix_local_foods_name_uz_cyrillic ON local_foods USING btree (name_uz_cyrillic);'),
    ('local_foods', 'CREATE INDEX ix_local_foods_name_uz_latin ON local_foods USING btree (name_uz_latin);'),
    ('supplement_catalogue', 'CREATE INDEX ix_supplement_catalogue_canonical_name_en ON supplement_catalogue USING btree (canonical_name_en);'),
    ('supplement_catalogue', 'CREATE INDEX ix_supplement_catalogue_name_ru ON supplement_catalogue USING btree (name_ru);'),
    ('supplement_catalogue', 'CREATE INDEX ix_supplement_catalogue_name_uz ON supplement_catalogue USING btree (name_uz);'),
)


def downgrade() -> None:
    import sqlalchemy as _sa

    present = set(_sa.inspect(op.get_bind()).get_table_names())
    missing = {table for table, _ in _FROZEN_DDL if table not in present}
    for table, statement in _FROZEN_DDL:
        if table in missing:
            op.execute(statement)
