"""v1214: the patient AI-consent table is dropped (owner decision 2026-10-09).

Owner: "remove that, we don't need it, remove it from the system and its tails; the doctor will
confirm after reviewing the plan." A generated plan reaches a patient only after the doctor confirms
it; no patient consent flag gates anything, and no consent-for-AI record is kept. v1213 had renamed
the table in place (ai_consents -> retired_consent_records, same rows, same oid, same constraint,
index, sequence and policy names) and kept it as a GDPR consent-history archive; the archive, its
model, the GDPR `retired_consent_history` export field and GET /api/gdpr/consent-history are removed
with this revision, so nothing reads or writes the table any more. Other consents
(patient_consent_records and every per-purpose consent column) are untouched.

DEPLOY STEP (before `alembic upgrade`, run by the operator, mandatory): take a data dump of the one
table, so the drop is reversible:

    pg_dump --format=custom --data-only --table=public.retired_consent_records \
        --file=retired_consent_records-<release>.dump "$DATABASE_URL"

and keep the file with the release record. Upgrade drops the table with its rows, its owned id
sequence (ai_consents_id_seq), its primary key, three indexes, both foreign keys, FORCE row-level
security and its policies (DROP TABLE takes every dependent object, nothing else in the schema).

Downgrade (`alembic downgrade v1213_research_consent_retirement`) rebuilds EXACTLY the empty schema
v1213 leaves on PostgreSQL: the v1208 table as pg_dump recorded it (the frozen DDL below, identical
to v1209_drop_ai_consents' record of staging, 2026-10-09), its clinic-isolation policy from the
frozen RLS builder (alembic/frozen/rls_20261005.py, as stage 2 / v1005 installed it), the restrictive
API context guard where this database carries it on its other tenant tables (v1145), and then v1213's
own steps on that empty table (add retired_choices_audit, drop the five choice columns, rename), so
attribute numbers, names and flags are the ones v1213 produced. Rows come back only from the dump:

    pg_restore --data-only --table=retired_consent_records --dbname="$DATABASE_URL" \
        retired_consent_records-<release>.dump

Other dialects (the SQLite test harness) get the same columns through portable DDL.

Revision ID: v1214_drop_ai_consent_table
Revises: v1213_research_consent_retirement
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "v1214_drop_ai_consent_table"
down_revision = "v1213_research_consent_retirement"
branch_labels = None
depends_on = None

TABLE = "retired_consent_records"
# The name v1208 created and v1213 renamed; constraint, index, sequence and policy names keep it.
ORIGINAL = "ai_consents"
CHOICE_FIELDS = ("ai_plan_generation", "ai_exercise_recommendations", "ai_progress_analysis",
                 "ai_feedback_processing", "data_for_research")

# pg_dump -s -t public.ai_consents, staging at v1208_exercise_media_registrations (2026-10-09),
# without the ownership, grant and policy lines (policies are rebuilt below from their frozen builders).
_FROZEN_V1208_DDL = (
    "CREATE TABLE ai_consents (\n"
    "    id integer NOT NULL,\n"
    "    patient_id integer NOT NULL,\n"
    "    ai_plan_generation boolean NOT NULL,\n"
    "    ai_exercise_recommendations boolean NOT NULL,\n"
    "    ai_progress_analysis boolean NOT NULL,\n"
    "    ai_feedback_processing boolean NOT NULL,\n"
    "    data_for_research boolean NOT NULL,\n"
    "    consent_version character varying(20) NOT NULL,\n"
    "    consent_text_hash character varying(64),\n"
    "    ip_address character varying(45),\n"
    "    user_agent character varying(500),\n"
    "    consented_at timestamp with time zone DEFAULT now() NOT NULL,\n"
    "    updated_at timestamp with time zone,\n"
    "    is_withdrawn boolean NOT NULL,\n"
    "    withdrawn_at timestamp with time zone,\n"
    "    withdrawal_reason text,\n"
    "    clinic_id integer\n"
    ")",
    "CREATE SEQUENCE ai_consents_id_seq AS integer START WITH 1 INCREMENT BY 1 NO MINVALUE NO MAXVALUE CACHE 1",
    "ALTER SEQUENCE ai_consents_id_seq OWNED BY ai_consents.id",
    "ALTER TABLE ONLY ai_consents ALTER COLUMN id SET DEFAULT nextval('ai_consents_id_seq'::regclass)",
    "ALTER TABLE ONLY ai_consents ADD CONSTRAINT ai_consents_pkey PRIMARY KEY (id)",
    "CREATE INDEX ix_ai_consents_clinic_id ON ai_consents USING btree (clinic_id)",
    "CREATE INDEX ix_ai_consents_id ON ai_consents USING btree (id)",
    "CREATE INDEX ix_ai_consents_patient_id ON ai_consents USING btree (patient_id)",
    "ALTER TABLE ONLY ai_consents ADD CONSTRAINT ai_consents_clinic_id_fkey "
    "FOREIGN KEY (clinic_id) REFERENCES clinics(id) ON DELETE CASCADE",
    "ALTER TABLE ONLY ai_consents ADD CONSTRAINT ai_consents_patient_id_fkey "
    "FOREIGN KEY (patient_id) REFERENCES patients(id) ON DELETE CASCADE",
)


def _frozen(name):
    """A helper frozen in alembic/frozen (DD-9): never the live application module."""
    key = f"alembic_frozen_{name}"
    if key not in sys.modules:
        path = Path(__file__).resolve().parents[1] / "frozen" / f"{name}.py"
        spec = importlib.util.spec_from_file_location(key, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


def upgrade() -> None:
    bind = op.get_bind()
    if TABLE in sa.inspect(bind).get_table_names():
        # DROP TABLE takes its policies, indexes, constraints and the OWNED BY sequence with it.
        op.execute(sa.text(f"DROP TABLE {TABLE}"))


def _portable_v1213_table() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("consent_version", sa.String(20), nullable=False),
        sa.Column("consent_text_hash", sa.String(64), nullable=True),
        sa.Column("ip_address", sa.String(45), nullable=True),
        sa.Column("user_agent", sa.String(500), nullable=True),
        sa.Column("consented_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_withdrawn", sa.Boolean(), nullable=False),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("withdrawal_reason", sa.Text(), nullable=True),
        sa.Column("clinic_id", sa.Integer(), sa.ForeignKey("clinics.id", ondelete="CASCADE"), nullable=True),
        sa.Column("retired_choices_audit", sa.JSON(), nullable=True),
    )
    op.create_index(f"ix_{ORIGINAL}_clinic_id", TABLE, ["clinic_id"])
    op.create_index(f"ix_{ORIGINAL}_id", TABLE, ["id"])
    op.create_index(f"ix_{ORIGINAL}_patient_id", TABLE, ["patient_id"])


def downgrade() -> None:
    bind = op.get_bind()
    if TABLE in sa.inspect(bind).get_table_names():
        return
    if bind.dialect.name != "postgresql":
        _portable_v1213_table()
        return
    # 1. The v1208 table, exactly as v1209_drop_ai_consents records it, with its policies.
    for statement in _FROZEN_V1208_DDL:
        op.execute(sa.text(statement))
    rls = _frozen("rls_20261005")
    for statement in rls._policy_sql(ORIGINAL, strict=rls.strict_rls_enabled()):
        op.execute(sa.text(statement))
    guard = _frozen("rls_context_guard_20261005")
    roles = bind.execute(sa.text(
        "SELECT DISTINCT unnest(roles)::text FROM pg_policies "
        "WHERE schemaname = 'public' AND policyname = :policy AND tablename NOT IN (:original, :table)"
    ), {"policy": guard.POLICY_NAME, "original": ORIGINAL, "table": TABLE}).scalars().all()
    quote = bind.dialect.identifier_preparer.quote
    for role in sorted(roles):
        for statement in guard.context_guard_sql(ORIGINAL, role, quote=quote):
            op.execute(sa.text(statement))
    # 2. v1213's own steps on the empty table, in its order: the archive column is added before
    # the choice columns are dropped, so attribute numbers match what v1213 left. The column
    # drops below are lossless only because the table was created empty a moment ago: prove it
    # (the R3 rule, alembic/frozen/history_preservation_20261009.py) rather than assume it.
    _frozen("history_preservation_20261009").refuse_if_present(
        bind, ORIGINAL, "TRUE", "The rebuilt consent table must be empty before v1213's column drops; downgrade refused",
    )
    op.add_column(ORIGINAL, sa.Column("retired_choices_audit", sa.JSON(), nullable=True))
    for field in CHOICE_FIELDS:
        op.drop_column(ORIGINAL, field)
    op.rename_table(ORIGINAL, TABLE)
