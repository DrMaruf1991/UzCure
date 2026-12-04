"""v1173: plan-generation schema hygiene (DB-4, DB-5, DD-5, E4-5).

DB-4  `plan_generation_jobs.status` gets ck_plan_generation_jobs_status over
      the nine statuses of models/plan_generation_job.JOB_STATUSES. Five
      modules write the status; nothing refused a value outside the set. Rows
      that already break it are NOT rewritten: the upgrade refuses and names
      the values, so an operator decides.
DD-5  `plan_generation_jobs.doctor_id` is NOT NULL and its key was ON DELETE
      SET NULL (v943): deleting any doctor with jobs raised a NOT NULL
      violation. A generation record keeps its author, so the key RESTRICTs.
DB-5  Redundant indexes are dropped: ix_plan_generation_jobs_doctor_id (a
      prefix of uq_plan_job_inflight_hash and the Inbox index),
      ix_plan_generation_calls_job_id (a prefix of
      ix_plan_calls_job_attempt_index), ix_ec_lookup (a copy of the unique
      evidence_cache lookup key) and ix_ec_condition (a prefix of
      ix_ec_cond_interv).
DD-12 Drift the engine meets: `llm_usage_logs.patient_id` has the index the
      model declares (ix_llm_usage_logs_patient_id; per-patient erasure
      scanned the table without it), and `plan_exercises.video_evidence_level`
      is TEXT like the model and its v1106-widened siblings (live varchar(20)).
      Host-table drift (users timestamps, outcome_assessments.score_unit,
      progress_snapshots.snapshot_date, index names) is the host's.
E4-5  The orphan enum types `invitestatus` and `messagetype` (no column uses
      them; the models now declare non-native enums) are dropped when nothing
      depends on them.

The constraint and key changes are PostgreSQL-only (the ORM-built SQLite schema
carries them from the models). Downgrade restores the key, the constraint's
absence and the four indexes; the orphan enum types are not recreated (no
column ever used them).

Revision ID: v1173_plan_job_schema_hygiene
Revises: v1172_drop_dormant_clinical_rule_tables
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import inspect, text

revision = "v1173_plan_job_schema_hygiene"
down_revision = "v1172_drop_dormant_clinical_rule_tables"
branch_labels = None
depends_on = None

JOB_STATUSES = (
    "queued", "running", "succeeded", "failed", "cancelled",
    "needs_clinician_input", "approving", "approved", "rejected",
)
STATUS_CHECK = "ck_plan_generation_jobs_status"
_STATUS_SQL = "status IN (" + ", ".join(f"'{s}'" for s in JOB_STATUSES) + ")"
DOCTOR_FK = "plan_generation_jobs_doctor_id_fkey"
# (index, table, columns) — recreated by downgrade.
REDUNDANT_INDEXES = (
    ("ix_plan_generation_jobs_doctor_id", "plan_generation_jobs", ["doctor_id"]),
    ("ix_plan_generation_calls_job_id", "plan_generation_calls", ["job_id"]),
    ("ix_ec_lookup", "evidence_cache", ["lookup_key"]),
    ("ix_ec_condition", "evidence_cache", ["condition"]),
)
ORPHAN_ENUMS = ("invitestatus", "messagetype")
USAGE_PATIENT_INDEX = ("ix_llm_usage_logs_patient_id", "llm_usage_logs", ["patient_id"])


def _indexes(bind, table: str) -> set[str]:
    if table not in inspect(bind).get_table_names():
        return set()
    return {ix.get("name") for ix in inspect(bind).get_indexes(table)}


def upgrade() -> None:
    bind = op.get_bind()
    for name, table, _columns in REDUNDANT_INDEXES:
        if name in _indexes(bind, table):
            op.drop_index(name, table_name=table)
    name, table, columns = USAGE_PATIENT_INDEX
    if table in inspect(bind).get_table_names() and name not in _indexes(bind, table):
        op.create_index(name, table, columns)
    if bind.dialect.name != "postgresql":
        return
    bind.execute(text("SET LOCAL lock_timeout = '5s'"))
    if "plan_exercises" in inspect(bind).get_table_names():
        bind.execute(text("ALTER TABLE plan_exercises ALTER COLUMN video_evidence_level TYPE TEXT"))
    stray = bind.execute(text(
        f"SELECT DISTINCT status FROM plan_generation_jobs WHERE NOT ({_STATUS_SQL})"
    )).scalars().all()
    if stray:
        raise RuntimeError(f"v1173: plan_generation_jobs holds statuses outside the set: {sorted(stray)}")
    bind.execute(text(f"ALTER TABLE plan_generation_jobs DROP CONSTRAINT IF EXISTS {STATUS_CHECK}"))
    bind.execute(text(
        f"ALTER TABLE plan_generation_jobs ADD CONSTRAINT {STATUS_CHECK} CHECK ({_STATUS_SQL}) NOT VALID"
    ))
    bind.execute(text(f"ALTER TABLE plan_generation_jobs VALIDATE CONSTRAINT {STATUS_CHECK}"))
    bind.execute(text(f"ALTER TABLE plan_generation_jobs DROP CONSTRAINT IF EXISTS {DOCTOR_FK}"))
    bind.execute(text(
        f"ALTER TABLE plan_generation_jobs ADD CONSTRAINT {DOCTOR_FK} FOREIGN KEY (doctor_id) "
        "REFERENCES users(id) ON DELETE RESTRICT NOT VALID"
    ))
    bind.execute(text(f"ALTER TABLE plan_generation_jobs VALIDATE CONSTRAINT {DOCTOR_FK}"))
    for enum_name in ORPHAN_ENUMS:
        # Only a type no column, domain or array depends on.
        bind.execute(text(f"""
            DO $$
            BEGIN
                IF EXISTS (SELECT 1 FROM pg_type t WHERE t.typname = '{enum_name}'
                           AND t.typnamespace = current_schema()::regnamespace)
                   AND NOT EXISTS (SELECT 1 FROM pg_depend d JOIN pg_type t ON d.refobjid = t.oid
                                   WHERE t.typname = '{enum_name}'
                                   AND t.typnamespace = current_schema()::regnamespace
                                   AND d.deptype = 'n')
                   AND NOT EXISTS (SELECT 1 FROM pg_attribute a JOIN pg_type t ON a.atttypid = t.oid
                                   WHERE t.typname = '{enum_name}' AND NOT a.attisdropped
                                   AND t.typnamespace = current_schema()::regnamespace) THEN
                    EXECUTE 'DROP TYPE {enum_name}';
                END IF;
            END $$;
        """))


def downgrade() -> None:
    bind = op.get_bind()
    # The widened column stays: narrowing TEXT back to varchar(20) could truncate
    # a stored value. The usage index is this revision's own (no earlier revision
    # creates it), so it goes: kept, it was dropped later by v102's DROP TABLE,
    # not by its owner (E5 per-revision downgrade audit).
    name, table, _ = USAGE_PATIENT_INDEX
    op.execute(f"DROP INDEX IF EXISTS {name}")
    for name, table, columns in REDUNDANT_INDEXES:
        present = _indexes(bind, table)
        if table in inspect(bind).get_table_names() and name not in present:
            op.create_index(name, table, columns)
    if bind.dialect.name != "postgresql":
        return
    bind.execute(text(f"ALTER TABLE plan_generation_jobs DROP CONSTRAINT IF EXISTS {STATUS_CHECK}"))
    bind.execute(text(f"ALTER TABLE plan_generation_jobs DROP CONSTRAINT IF EXISTS {DOCTOR_FK}"))
    bind.execute(text(
        f"ALTER TABLE plan_generation_jobs ADD CONSTRAINT {DOCTOR_FK} FOREIGN KEY (doctor_id) "
        "REFERENCES users(id) ON DELETE SET NULL"
    ))
