"""v921: Drop hardcoded deterministic tables

The canned per-condition content tables below were removed from the codebase
on 2026-04-22 because they violated MyRehab's "plan must be individualized
per patient" architecture directive. The LLM now composes per-patient
diet/supplements/outcome scales/RTW using the validated internal registry
(exercise_library, drug-class registry, PGx, drug-safety oracle, safety
rules) passed in as prompt context.

Dropped:
- ``safe_fallback_library``  (15 canned fallback exercises)
- ``safe_fallback_shells``   (9 per-specialty canned plan shells)
- ``diet_rules``             (1 row, generic per-condition diet text)
- ``supplement_rules``       (1 row, generic per-condition supplement text)

Kept:
- ``safe_fallback_used_log`` — still used by fortress_audit for FDA SaMD
  audit-trail compliance; FK to safe_fallback_library dropped.
- ``registry_gap_tracker``   — orthogonal gap-analysis telemetry.
- ``exercise_library``       — the validated internal registry (moat, per
  the MyRehab architecture vision).

Revision ID: v921_drop_hardcoded_determin
Revises: v920_drop_jitsi_residue
Create Date: 2026-04-22
"""
from typing import Union

from alembic import op

revision: str = "v921_drop_hardcoded_determin"
down_revision: Union[str, None] = "v920_drop_jitsi_residue"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Drop the FK from safe_fallback_used_log → safe_fallback_library before
    # dropping the parent table. The constraint name may vary by deploy; use a
    # safe IF-EXISTS approach.
    op.execute("""
        DO $$
        DECLARE
            constraint_name_var TEXT;
        BEGIN
            SELECT conname INTO constraint_name_var
            FROM pg_constraint
            WHERE conrelid = 'public.safe_fallback_used_log'::regclass
              AND contype = 'f'
              AND confrelid = 'public.safe_fallback_library'::regclass
            LIMIT 1;

            IF constraint_name_var IS NOT NULL THEN
                EXECUTE format('ALTER TABLE public.safe_fallback_used_log DROP CONSTRAINT %I', constraint_name_var);
            END IF;
        EXCEPTION WHEN undefined_table THEN
            -- safe_fallback_library already gone; nothing to drop.
            NULL;
        END $$;
    """)

    # Widen fallback_id to VARCHAR(40). After the library was removed, the field
    # now stores free-text identifiers for fortress-audit purposes — registry
    # ``exercise_id`` values or internal decision codes which frequently exceed
    # the original 20-character cap (e.g. ``EX_NEURO_SIT_TO_STAND_ASSISTED`` is
    # 30 chars). Matches the updated ORM in
    # ``app/models/safe_fallback_used_log.py``.
    op.execute("""
        ALTER TABLE public.safe_fallback_used_log
        ALTER COLUMN fallback_id TYPE VARCHAR(40)
    """)

    # Drop the canned content tables. CASCADE to clean any stray dependent
    # objects (indexes, triggers) we may not know about.
    op.execute("DROP TABLE IF EXISTS public.safe_fallback_library CASCADE")
    op.execute("DROP TABLE IF EXISTS public.safe_fallback_shells CASCADE")
    op.execute("DROP TABLE IF EXISTS public.diet_rules CASCADE")
    op.execute("DROP TABLE IF EXISTS public.supplement_rules CASCADE")


# The exact DDL of the four dropped tables as `alembic upgrade
# v920_drop_jitsi_residue` leaves them on PostgreSQL 16 (pg_dump, frozen
# 2026-10-05). The downgrade restores this EMPTY schema only: restoring the canned
# rows would put hardcoded clinical content back (precedent v1172). It used to
# raise, so `alembic downgrade base` could never pass this revision (E5).
_FROZEN_DDL = (
    ('diet_rules', 'CREATE TABLE diet_rules (\n    id integer NOT NULL,\n    condition_key character varying(50) NOT NULL,\n    diet_type_en character varying(200),\n    diet_type_ru character varying(200),\n    diet_type_uz character varying(200),\n    caloric_target_en character varying(200),\n    caloric_target_ru character varying(200),\n    caloric_target_uz character varying(200),\n    key_principles_en json,\n    key_principles_ru json,\n    key_principles_uz json,\n    restrictions_en json,\n    restrictions_ru json,\n    restrictions_uz json,\n    hydration character varying(200),\n    evidence character varying(500),\n    is_active boolean,\n    created_at timestamp with time zone DEFAULT now(),\n    updated_at timestamp with time zone DEFAULT now()\n);'),
    ('diet_rules', 'CREATE SEQUENCE diet_rules_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('diet_rules', 'ALTER SEQUENCE diet_rules_id_seq OWNED BY diet_rules.id;'),
    ('safe_fallback_library', "CREATE TABLE safe_fallback_library (\n    id integer NOT NULL,\n    fallback_id character varying(20) NOT NULL,\n    name_en character varying(255) NOT NULL,\n    name_ru character varying(255),\n    name_uz character varying(255),\n    description_en text NOT NULL,\n    description_ru text,\n    description_uz text,\n    category character varying(30) NOT NULL,\n    applicable_specialties character varying[],\n    applicable_phases character varying[],\n    contraindications_icd10 character varying[] DEFAULT '{}'::character varying[],\n    excluded_tags character varying[] DEFAULT '{}'::character varying[],\n    dose_default json NOT NULL,\n    is_supervised boolean DEFAULT false,\n    video_id character varying(50),\n    evidence_source character varying(255) NOT NULL,\n    evidence_tier integer DEFAULT 1 NOT NULL,\n    version integer DEFAULT 1,\n    is_active boolean DEFAULT true\n);"),
    ('safe_fallback_library', 'CREATE SEQUENCE safe_fallback_library_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('safe_fallback_library', 'ALTER SEQUENCE safe_fallback_library_id_seq OWNED BY safe_fallback_library.id;'),
    ('safe_fallback_shells', 'CREATE TABLE safe_fallback_shells (\n    id integer NOT NULL,\n    specialty character varying(50) NOT NULL,\n    short_term_goals_en json,\n    short_term_goals_ru json,\n    short_term_goals_uz json,\n    long_term_goals_en json,\n    long_term_goals_ru json,\n    long_term_goals_uz json,\n    phase_focus_en character varying(500),\n    phase_focus_ru character varying(500),\n    phase_focus_uz character varying(500),\n    precautions_en character varying(1000),\n    precautions_ru character varying(1000),\n    precautions_uz character varying(1000),\n    red_flags_en json,\n    red_flags_ru json,\n    red_flags_uz json,\n    is_active boolean,\n    created_at timestamp with time zone DEFAULT now()\n);'),
    ('safe_fallback_shells', 'CREATE SEQUENCE safe_fallback_shells_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('safe_fallback_shells', 'ALTER SEQUENCE safe_fallback_shells_id_seq OWNED BY safe_fallback_shells.id;'),
    ('supplement_rules', 'CREATE TABLE supplement_rules (\n    id integer NOT NULL,\n    condition_key character varying(50) NOT NULL,\n    supplements json,\n    disclaimer_en character varying(500),\n    disclaimer_ru character varying(500),\n    disclaimer_uz character varying(500),\n    is_active boolean,\n    created_at timestamp with time zone DEFAULT now()\n);'),
    ('supplement_rules', 'CREATE SEQUENCE supplement_rules_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('supplement_rules', 'ALTER SEQUENCE supplement_rules_id_seq OWNED BY supplement_rules.id;'),
    ('diet_rules', "ALTER TABLE ONLY diet_rules ALTER COLUMN id SET DEFAULT nextval('diet_rules_id_seq'::regclass);"),
    ('safe_fallback_library', "ALTER TABLE ONLY safe_fallback_library ALTER COLUMN id SET DEFAULT nextval('safe_fallback_library_id_seq'::regclass);"),
    ('safe_fallback_shells', "ALTER TABLE ONLY safe_fallback_shells ALTER COLUMN id SET DEFAULT nextval('safe_fallback_shells_id_seq'::regclass);"),
    ('supplement_rules', "ALTER TABLE ONLY supplement_rules ALTER COLUMN id SET DEFAULT nextval('supplement_rules_id_seq'::regclass);"),
    ('diet_rules', 'ALTER TABLE ONLY diet_rules\n    ADD CONSTRAINT diet_rules_condition_key_key UNIQUE (condition_key);'),
    ('diet_rules', 'ALTER TABLE ONLY diet_rules\n    ADD CONSTRAINT diet_rules_pkey PRIMARY KEY (id);'),
    ('safe_fallback_library', 'ALTER TABLE ONLY safe_fallback_library\n    ADD CONSTRAINT safe_fallback_library_fallback_id_key UNIQUE (fallback_id);'),
    ('safe_fallback_library', 'ALTER TABLE ONLY safe_fallback_library\n    ADD CONSTRAINT safe_fallback_library_pkey PRIMARY KEY (id);'),
    ('safe_fallback_shells', 'ALTER TABLE ONLY safe_fallback_shells\n    ADD CONSTRAINT safe_fallback_shells_pkey PRIMARY KEY (id);'),
    ('safe_fallback_shells', 'ALTER TABLE ONLY safe_fallback_shells\n    ADD CONSTRAINT safe_fallback_shells_specialty_key UNIQUE (specialty);'),
    ('supplement_rules', 'ALTER TABLE ONLY supplement_rules\n    ADD CONSTRAINT supplement_rules_condition_key_key UNIQUE (condition_key);'),
    ('supplement_rules', 'ALTER TABLE ONLY supplement_rules\n    ADD CONSTRAINT supplement_rules_pkey PRIMARY KEY (id);'),
    ('safe_fallback_library', 'CREATE INDEX ix_safe_fallback_library_is_active ON safe_fallback_library USING btree (is_active);'),
)


def downgrade() -> None:
    import sqlalchemy as sa

    bind = op.get_bind()
    present = set(sa.inspect(bind).get_table_names())
    missing = {table for table, _ in _FROZEN_DDL if table not in present}
    for table, statement in _FROZEN_DDL:
        if table in missing:
            op.execute(statement)
    # fallback_id returns to VARCHAR(20) only when every stored value fits; a
    # longer identifier written since is kept, never truncated.
    too_long = bind.execute(
        sa.text("SELECT 1 FROM safe_fallback_used_log WHERE length(fallback_id) > 20 LIMIT 1")
    ).first()
    if too_long is None:
        op.execute("ALTER TABLE safe_fallback_used_log ALTER COLUMN fallback_id TYPE VARCHAR(20)")
    # The foreign key to the (now empty) library is restored without checking the
    # existing log rows, which name entries the library no longer holds.
    if "safe_fallback_library" in missing:
        op.execute(
            "ALTER TABLE safe_fallback_used_log ADD CONSTRAINT safe_fallback_used_log_fallback_id_fkey "
            "FOREIGN KEY (fallback_id) REFERENCES safe_fallback_library(fallback_id) NOT VALID"
        )
