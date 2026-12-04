"""drug-table teardown: drop the 10 hardcoded drug tables (V1)

The deterministic drug oracle and every code surface that read these tables have
been removed; drug-interaction reasoning is now produced entirely by the external
LLM layer (grounded by V4/PMID/NCBI evidence) and is no longer backed by hardcoded
seed tables. This migration drops the now-unused tables.

It is reversible: ``downgrade()`` recreates the tables exactly as v1007 leaves
them (frozen pg_dump DDL, below), so a downgrade restores the schema (data is not
restored -- these were seed tables).

Drops (upgrade) / recreates (downgrade), in FK-safe order:
  drug_specific_overrides  (FK -> drug_exercise_interactions)  [dropped first]
  drug_exercise_interactions
  rehab_ddi_pairs
  medication_rules
  drug_local_aliases
  drug_diagnosis_alerts
  drug_therapeutic_ranges
  drug_washout_periods
  food_drug_interactions
  drug_nutrition_rules

Revision ID: v1010_drop_drug_tables
Revises: v1007_cross_clinic_access
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "v1010_drop_drug_tables"
down_revision = "v1007_cross_clinic_access"
branch_labels = None
depends_on = None


# Tables to drop, in an order safe for foreign keys (children before parents).
# drug_specific_overrides has an FK to drug_exercise_interactions, so it goes first.
_DROP_ORDER = [
    "drug_specific_overrides",
    "drug_exercise_interactions",
    "rehab_ddi_pairs",
    "medication_rules",
    "drug_local_aliases",
    "drug_diagnosis_alerts",
    "drug_therapeutic_ranges",
    "drug_washout_periods",
    "food_drug_interactions",
    "drug_nutrition_rules",
]


def _has_table(bind, name: str) -> bool:
    return sa.inspect(bind).has_table(name)


def upgrade() -> None:
    bind = op.get_bind()
    # Idempotent + safe: only drop tables that actually exist on this database.
    for table in _DROP_ORDER:
        if _has_table(bind, table):
            op.drop_table(table)


# The exact DDL of the tables this revision drops, as `alembic upgrade
# v1007_cross_clinic_access` leaves them on PostgreSQL 16 (pg_dump, frozen
# 2026-10-05). The downgrade used to rebuild them from the ORM models of the day,
# which lacked v939's translated columns, v940's versioning columns and their
# foreign keys and every server default; v940's downgrade then failed on the
# missing medication_rules_previous_revision_id_fkey (E5 downgrade chain).
# food_drug_interactions, drug_therapeutic_ranges and drug_washout_periods are not
# here: v952 drops them whenever present, so this revision never finds them.
_FROZEN_DDL = (
    ('drug_diagnosis_alerts', 'CREATE TABLE drug_diagnosis_alerts (\n    id integer NOT NULL,\n    alert_type character varying(20) NOT NULL,\n    drug_class_code character varying(10),\n    rxcui integer,\n    diagnosis_icd10 character varying(10) NOT NULL,\n    severity character varying(10) NOT NULL,\n    alert_title text NOT NULL,\n    clinical_explanation text NOT NULL,\n    patient_risk_factors text,\n    rehab_impact text NOT NULL,\n    evidence_sources character varying[] NOT NULL,\n    alternative_drugs text,\n    recommended_action text NOT NULL,\n    evidence_tier integer DEFAULT 1,\n    version integer DEFAULT 1,\n    is_active boolean DEFAULT true,\n    rehab_impact_uz text,\n    rehab_impact_ru text,\n    alert_title_uz text,\n    alert_title_ru text\n);'),
    ('drug_diagnosis_alerts', 'CREATE SEQUENCE drug_diagnosis_alerts_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('drug_diagnosis_alerts', 'ALTER SEQUENCE drug_diagnosis_alerts_id_seq OWNED BY drug_diagnosis_alerts.id;'),
    ('drug_exercise_interactions', "CREATE TABLE drug_exercise_interactions (\n    id integer NOT NULL,\n    drug_class_code character varying(10) NOT NULL,\n    drug_class_name character varying(100) NOT NULL,\n    interaction_type character varying(20) NOT NULL,\n    modification_rule text NOT NULL,\n    excluded_exercise_tags character varying[] DEFAULT '{}'::character varying[] NOT NULL,\n    modified_dose_rules json,\n    priority integer DEFAULT 100,\n    evidence_source character varying(255) NOT NULL,\n    evidence_tier integer DEFAULT 2 NOT NULL,\n    version integer DEFAULT 1,\n    last_reviewed date NOT NULL,\n    reviewed_by character varying(100),\n    is_active boolean DEFAULT true,\n    created_at timestamp with time zone DEFAULT now()\n);"),
    ('drug_exercise_interactions', 'CREATE SEQUENCE drug_exercise_interactions_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('drug_exercise_interactions', 'ALTER SEQUENCE drug_exercise_interactions_id_seq OWNED BY drug_exercise_interactions.id;'),
    ('drug_local_aliases', "CREATE TABLE drug_local_aliases (\n    id integer NOT NULL,\n    local_name character varying(255) NOT NULL,\n    local_name_normalized character varying(255) NOT NULL,\n    international_ingredient character varying(255) NOT NULL,\n    rxcui integer,\n    atc_code character varying(10) NOT NULL,\n    drug_class character varying(50),\n    country character varying(5) DEFAULT 'UZ'::character varying,\n    common_doses character varying[],\n    us_marketed boolean DEFAULT false,\n    is_verified boolean DEFAULT false,\n    verified_by character varying(100),\n    version integer DEFAULT 1,\n    created_at timestamp with time zone DEFAULT now(),\n    updated_at timestamp with time zone DEFAULT now()\n);"),
    ('drug_local_aliases', 'CREATE SEQUENCE drug_local_aliases_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('drug_local_aliases', 'ALTER SEQUENCE drug_local_aliases_id_seq OWNED BY drug_local_aliases.id;'),
    ('drug_nutrition_rules', "CREATE TABLE drug_nutrition_rules (\n    id uuid NOT NULL,\n    atc_code character varying(10) NOT NULL,\n    atc_description character varying(100) NOT NULL,\n    drug_example character varying(100),\n    nutrient character varying(100) NOT NULL,\n    nutrient_category character varying(50),\n    interaction_type character varying(30) NOT NULL,\n    severity character varying(10) NOT NULL,\n    mechanism text NOT NULL,\n    clinical_significance text NOT NULL,\n    rehab_relevance text,\n    exercise_impact text,\n    monitoring_required text,\n    dietary_guidance_en text NOT NULL,\n    dietary_guidance_ru text,\n    dietary_guidance_uz text,\n    evidence_source text NOT NULL,\n    evidence_level character varying(1) DEFAULT 'B'::character varying,\n    last_reviewed timestamp with time zone,\n    is_active boolean DEFAULT true,\n    requires_monitoring boolean DEFAULT false,\n    version integer DEFAULT 1,\n    created_at timestamp with time zone DEFAULT now(),\n    updated_at timestamp with time zone DEFAULT now()\n);"),
    ('drug_specific_overrides', 'CREATE TABLE drug_specific_overrides (\n    id integer NOT NULL,\n    rxcui integer,\n    atc_code character varying(10) NOT NULL,\n    drug_name character varying(255) NOT NULL,\n    override_type character varying(20) NOT NULL,\n    override_rule text NOT NULL,\n    overrides_class_rule integer,\n    priority integer DEFAULT 10,\n    evidence_source character varying(255),\n    version integer DEFAULT 1,\n    is_active boolean DEFAULT true\n);'),
    ('drug_specific_overrides', 'CREATE SEQUENCE drug_specific_overrides_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('drug_specific_overrides', 'ALTER SEQUENCE drug_specific_overrides_id_seq OWNED BY drug_specific_overrides.id;'),
    ('medication_rules', 'CREATE TABLE medication_rules (\n    id integer NOT NULL,\n    drug_name character varying(100) NOT NULL,\n    drug_class character varying(100) NOT NULL,\n    constraints jsonb NOT NULL,\n    exercise_flags jsonb,\n    is_active boolean DEFAULT true,\n    source character varying(300),\n    created_at timestamp with time zone DEFAULT now(),\n    updated_at timestamp with time zone DEFAULT now(),\n    text_uz jsonb,\n    text_ru jsonb,\n    revision integer DEFAULT 1 NOT NULL,\n    previous_revision_id integer,\n    change_reason text,\n    updated_by integer\n);'),
    ('medication_rules', 'CREATE SEQUENCE medication_rules_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('medication_rules', 'ALTER SEQUENCE medication_rules_id_seq OWNED BY medication_rules.id;'),
    ('rehab_ddi_pairs', 'CREATE TABLE rehab_ddi_pairs (\n    id integer NOT NULL,\n    drug_class_a character varying(10) NOT NULL,\n    drug_class_b character varying(10) NOT NULL,\n    rehab_impact text NOT NULL,\n    severity character varying(20) NOT NULL,\n    exercise_implication text NOT NULL,\n    modification_action text NOT NULL,\n    chain_group character varying(30),\n    evidence_source character varying(255),\n    version integer DEFAULT 1,\n    is_active boolean DEFAULT true,\n    rehab_impact_uz text,\n    rehab_impact_ru text\n);'),
    ('rehab_ddi_pairs', 'CREATE SEQUENCE rehab_ddi_pairs_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('rehab_ddi_pairs', 'ALTER SEQUENCE rehab_ddi_pairs_id_seq OWNED BY rehab_ddi_pairs.id;'),
    ('drug_diagnosis_alerts', "ALTER TABLE ONLY drug_diagnosis_alerts ALTER COLUMN id SET DEFAULT nextval('drug_diagnosis_alerts_id_seq'::regclass);"),
    ('drug_exercise_interactions', "ALTER TABLE ONLY drug_exercise_interactions ALTER COLUMN id SET DEFAULT nextval('drug_exercise_interactions_id_seq'::regclass);"),
    ('drug_local_aliases', "ALTER TABLE ONLY drug_local_aliases ALTER COLUMN id SET DEFAULT nextval('drug_local_aliases_id_seq'::regclass);"),
    ('drug_specific_overrides', "ALTER TABLE ONLY drug_specific_overrides ALTER COLUMN id SET DEFAULT nextval('drug_specific_overrides_id_seq'::regclass);"),
    ('medication_rules', "ALTER TABLE ONLY medication_rules ALTER COLUMN id SET DEFAULT nextval('medication_rules_id_seq'::regclass);"),
    ('rehab_ddi_pairs', "ALTER TABLE ONLY rehab_ddi_pairs ALTER COLUMN id SET DEFAULT nextval('rehab_ddi_pairs_id_seq'::regclass);"),
    ('drug_diagnosis_alerts', 'ALTER TABLE ONLY drug_diagnosis_alerts\n    ADD CONSTRAINT drug_diagnosis_alerts_pkey PRIMARY KEY (id);'),
    ('drug_exercise_interactions', 'ALTER TABLE ONLY drug_exercise_interactions\n    ADD CONSTRAINT drug_exercise_interactions_pkey PRIMARY KEY (id);'),
    ('drug_local_aliases', 'ALTER TABLE ONLY drug_local_aliases\n    ADD CONSTRAINT drug_local_aliases_pkey PRIMARY KEY (id);'),
    ('drug_nutrition_rules', 'ALTER TABLE ONLY drug_nutrition_rules\n    ADD CONSTRAINT drug_nutrition_rules_pkey PRIMARY KEY (id);'),
    ('drug_specific_overrides', 'ALTER TABLE ONLY drug_specific_overrides\n    ADD CONSTRAINT drug_specific_overrides_pkey PRIMARY KEY (id);'),
    ('medication_rules', 'ALTER TABLE ONLY medication_rules\n    ADD CONSTRAINT medication_rules_pkey PRIMARY KEY (id);'),
    ('rehab_ddi_pairs', 'ALTER TABLE ONLY rehab_ddi_pairs\n    ADD CONSTRAINT rehab_ddi_pairs_pkey PRIMARY KEY (id);'),
    ('rehab_ddi_pairs', 'ALTER TABLE ONLY rehab_ddi_pairs\n    ADD CONSTRAINT uq_ddi_pair UNIQUE (drug_class_a, drug_class_b);'),
    ('drug_local_aliases', 'CREATE INDEX idx_alias_atc ON drug_local_aliases USING btree (atc_code);'),
    ('drug_local_aliases', 'CREATE INDEX idx_alias_norm ON drug_local_aliases USING btree (local_name_normalized);'),
    ('drug_exercise_interactions', 'CREATE INDEX idx_dei_class ON drug_exercise_interactions USING btree (drug_class_code);'),
    ('drug_specific_overrides', 'CREATE INDEX idx_dso_atc ON drug_specific_overrides USING btree (atc_code);'),
    ('drug_nutrition_rules', 'CREATE UNIQUE INDEX ix_drug_nutrition_atc_nutrient ON drug_nutrition_rules USING btree (atc_code, nutrient);'),
    ('drug_nutrition_rules', 'CREATE INDEX ix_drug_nutrition_rules_atc_code ON drug_nutrition_rules USING btree (atc_code);'),
    ('drug_nutrition_rules', 'CREATE INDEX ix_drug_nutrition_rules_nutrient ON drug_nutrition_rules USING btree (nutrient);'),
    ('drug_nutrition_rules', 'CREATE INDEX ix_drug_nutrition_severity ON drug_nutrition_rules USING btree (severity);'),
    ('medication_rules', 'CREATE INDEX ix_medication_rules_class ON medication_rules USING btree (drug_class);'),
    ('medication_rules', 'CREATE INDEX ix_medication_rules_drug ON medication_rules USING btree (drug_name);'),
    ('drug_specific_overrides', 'ALTER TABLE ONLY drug_specific_overrides\n    ADD CONSTRAINT drug_specific_overrides_overrides_class_rule_fkey FOREIGN KEY (overrides_class_rule) REFERENCES drug_exercise_interactions(id);'),
    ('medication_rules', 'ALTER TABLE ONLY medication_rules\n    ADD CONSTRAINT medication_rules_previous_revision_id_fkey FOREIGN KEY (previous_revision_id) REFERENCES medication_rules(id) ON DELETE SET NULL;'),
    ('medication_rules', 'ALTER TABLE ONLY medication_rules\n    ADD CONSTRAINT medication_rules_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES users(id) ON DELETE SET NULL;'),
)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    missing = {table for table, _ in _FROZEN_DDL if not _has_table(bind, table)}
    for table, statement in _FROZEN_DDL:
        if table in missing:
            op.execute(statement)
