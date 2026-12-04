"""v1019: drop orphaned, never-populated columns

These columns exist in the database (added by historical feature migrations as
nullable columns) but are NOT declared on any ORM model, are never written by
any application code path (verified: the ORM only writes modeled columns, and no
raw INSERT/UPDATE names them), and are never backfilled by any migration. They
have therefore never held a value -> they are always NULL -> dropping them loses
no data. This is the same orphaned-schema class as the abandoned rehab_plan_*
split: schema left behind when a design moved its data elsewhere (plan-quality
and review metadata now live in ai_audit_logs, not on rehab_plans).

The two backfilled orphans (patient_medications.dosage, users.is_public_doctor_profile)
are intentionally NOT in this list -- they may hold real data and are handled
separately.

Data-safety: each column is dropped only after confirming it holds no data. If a
column unexpectedly contains data it is kept (not dropped) and logged, so the
migration can never delete data and never aborts a deploy.

Revision ID: v1019_drop_orphaned_columns
Revises: v1015_create_model_only_tables
Create Date: 2026-06-23
"""

from __future__ import annotations

import logging

from alembic import op
from sqlalchemy import inspect, text

# revision identifiers, used by Alembic.
revision = "v1019_drop_orphaned_columns"
down_revision = "v1015_create_model_only_tables"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

# (table, column) pairs: orphaned columns proven never-written by application
# code AND never backfilled by any migration -> always NULL -> safe to drop.
_ORPHANED_COLUMNS: list[tuple[str, str]] = [
    ("baseline_assessments", "doctor_id"),
    ("caregiver_alerts", "is_read"),
    ("caregiver_links", "access_level"),
    ("caregiver_links", "relationship"),
    ("compliance_logs", "compliance_rate"),
    ("compliance_logs", "date"),
    ("compliance_logs", "tasks_completed"),
    ("compliance_logs", "tasks_total"),
    ("condition_precautions", "absolute_contraindications"),
    ("condition_precautions", "relative_contraindications"),
    ("daily_tasks", "is_completed"),
    ("exercise_library", "icd11_codes"),
    ("patient_medications", "prescribing_doctor"),
    ("patients", "doctor_id"),
    ("plan_exercises", "video_thumbnail"),
    ("progress_snapshots", "created_by"),
    ("progress_snapshots", "function_score"),
    ("progress_snapshots", "mobility_score"),
    ("progress_snapshots", "notes"),
    ("progress_snapshots", "overall_progress"),
    ("progress_snapshots", "pain_score"),
    ("progress_snapshots", "strength_score"),
    ("rehab_plans", "audit_id"),
    ("rehab_plans", "coverage_score"),
    ("rehab_plans", "discovery_tier"),
    ("rehab_plans", "generation_timeout_s"),
    ("rehab_plans", "hallucination_report"),
    ("rehab_plans", "hallucination_score"),
    ("rehab_plans", "monitoring_validation_status"),
    ("rehab_plans", "phase_blueprint_key"),
    ("rehab_plans", "provider_used"),
    ("rehab_plans", "requires_review"),
    ("rehab_plans", "reviewed_at"),
    ("rehab_plans", "reviewed_by_id"),
    ("rehab_plans", "specialty_detected"),
    ("safety_rules", "change_reason"),
    ("safety_rules", "previous_revision_id"),
    ("safety_rules", "revision"),
    ("safety_rules", "text_ru"),
    ("safety_rules", "text_uz"),
    ("safety_rules", "updated_by"),
    ("universal_assessments", "assessed_at"),
    ("universal_assessments", "assessment_context"),
    ("universal_assessments", "assessor_id"),
    ("universal_assessments", "interpretation"),
    ("universal_assessments", "item_responses"),
    ("universal_assessments", "max_possible_score"),
    ("universal_assessments", "percentage_score"),
    ("universal_assessments", "plan_id"),
    ("universal_assessments", "scale_type"),
    ("universal_assessments", "scale_version"),
    ("universal_assessments", "subscale_scores"),
    ("universal_assessments", "total_score"),
]


def _column_exists(conn, table: str, column: str) -> bool:
    insp = inspect(conn)
    if not insp.has_table(table):
        return False
    return any(col["name"] == column for col in insp.get_columns(table))


def _column_has_data(conn, table: str, column: str) -> bool:
    # Quoted identifiers; LIMIT 1 keeps this O(1)-ish on an index/seq scan.
    row = conn.execute(
        text(f'SELECT 1 FROM "{table}" WHERE "{column}" IS NOT NULL LIMIT 1')
    ).first()
    return row is not None


def upgrade() -> None:
    conn = op.get_bind()
    kept: list[str] = []
    dropped = 0
    for table, column in _ORPHANED_COLUMNS:
        if not _column_exists(conn, table, column):
            continue  # already absent -> idempotent re-run
        if _column_has_data(conn, table, column):
            # DATA-SAFE: never drop a column that holds data. Keep + surface.
            kept.append(f"{table}.{column}")
            continue
        op.drop_column(table, column)
        dropped += 1
    logger.info("v1019: dropped %d orphaned always-NULL column(s)", dropped)
    if kept:
        logger.warning(
            "v1019: KEPT %d column(s) that unexpectedly held data (review "
            "before any future drop): %s",
            len(kept),
            ", ".join(sorted(kept)),
        )


# The exact definitions of the dropped columns and of the constraints and indexes
# on them, as `alembic upgrade v1015_create_model_only_tables` leaves them on
# PostgreSQL 16 (frozen 2026-10-05). The downgrade used to be a no-op, so every
# earlier revision whose downgrade names one of these (v940's
# safety_rules_previous_revision_id_fkey first) stopped `alembic downgrade base`.
# Restoring them restores no data: the upgrade drops a column only when it holds
# none.
_FROZEN_COLUMNS = (
    ('baseline_assessments', 'doctor_id', 'ALTER TABLE baseline_assessments ADD COLUMN IF NOT EXISTS doctor_id integer NOT NULL'),
    ('caregiver_alerts', 'is_read', 'ALTER TABLE caregiver_alerts ADD COLUMN IF NOT EXISTS is_read boolean DEFAULT false'),
    ('caregiver_links', 'access_level', "ALTER TABLE caregiver_links ADD COLUMN IF NOT EXISTS access_level character varying(50) DEFAULT 'view'::character varying"),
    ('caregiver_links', 'relationship', 'ALTER TABLE caregiver_links ADD COLUMN IF NOT EXISTS relationship character varying(100)'),
    ('compliance_logs', 'compliance_rate', 'ALTER TABLE compliance_logs ADD COLUMN IF NOT EXISTS compliance_rate double precision DEFAULT 0.0'),
    ('compliance_logs', 'date', 'ALTER TABLE compliance_logs ADD COLUMN IF NOT EXISTS date date NOT NULL'),
    ('compliance_logs', 'tasks_completed', 'ALTER TABLE compliance_logs ADD COLUMN IF NOT EXISTS tasks_completed integer DEFAULT 0'),
    ('compliance_logs', 'tasks_total', 'ALTER TABLE compliance_logs ADD COLUMN IF NOT EXISTS tasks_total integer DEFAULT 0'),
    ('condition_precautions', 'absolute_contraindications', 'ALTER TABLE condition_precautions ADD COLUMN IF NOT EXISTS absolute_contraindications jsonb'),
    ('condition_precautions', 'relative_contraindications', 'ALTER TABLE condition_precautions ADD COLUMN IF NOT EXISTS relative_contraindications jsonb'),
    ('daily_tasks', 'is_completed', 'ALTER TABLE daily_tasks ADD COLUMN IF NOT EXISTS is_completed boolean DEFAULT false'),
    ('exercise_library', 'icd11_codes', 'ALTER TABLE exercise_library ADD COLUMN IF NOT EXISTS icd11_codes jsonb'),
    ('patient_medications', 'prescribing_doctor', 'ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS prescribing_doctor character varying(200)'),
    ('patients', 'doctor_id', 'ALTER TABLE patients ADD COLUMN IF NOT EXISTS doctor_id integer'),
    ('plan_exercises', 'video_thumbnail', 'ALTER TABLE plan_exercises ADD COLUMN IF NOT EXISTS video_thumbnail character varying(500)'),
    ('progress_snapshots', 'created_by', 'ALTER TABLE progress_snapshots ADD COLUMN IF NOT EXISTS created_by integer'),
    ('progress_snapshots', 'function_score', 'ALTER TABLE progress_snapshots ADD COLUMN IF NOT EXISTS function_score double precision'),
    ('progress_snapshots', 'mobility_score', 'ALTER TABLE progress_snapshots ADD COLUMN IF NOT EXISTS mobility_score double precision'),
    ('progress_snapshots', 'notes', 'ALTER TABLE progress_snapshots ADD COLUMN IF NOT EXISTS notes text'),
    ('progress_snapshots', 'overall_progress', 'ALTER TABLE progress_snapshots ADD COLUMN IF NOT EXISTS overall_progress double precision'),
    ('progress_snapshots', 'pain_score', 'ALTER TABLE progress_snapshots ADD COLUMN IF NOT EXISTS pain_score double precision'),
    ('progress_snapshots', 'strength_score', 'ALTER TABLE progress_snapshots ADD COLUMN IF NOT EXISTS strength_score double precision'),
    ('rehab_plans', 'audit_id', 'ALTER TABLE rehab_plans ADD COLUMN IF NOT EXISTS audit_id character varying(36)'),
    ('rehab_plans', 'coverage_score', 'ALTER TABLE rehab_plans ADD COLUMN IF NOT EXISTS coverage_score double precision'),
    ('rehab_plans', 'discovery_tier', 'ALTER TABLE rehab_plans ADD COLUMN IF NOT EXISTS discovery_tier integer'),
    ('rehab_plans', 'generation_timeout_s', 'ALTER TABLE rehab_plans ADD COLUMN IF NOT EXISTS generation_timeout_s integer DEFAULT 480'),
    ('rehab_plans', 'hallucination_report', 'ALTER TABLE rehab_plans ADD COLUMN IF NOT EXISTS hallucination_report jsonb'),
    ('rehab_plans', 'hallucination_score', 'ALTER TABLE rehab_plans ADD COLUMN IF NOT EXISTS hallucination_score double precision'),
    ('rehab_plans', 'monitoring_validation_status', "ALTER TABLE rehab_plans ADD COLUMN IF NOT EXISTS monitoring_validation_status character varying(30) DEFAULT 'NOT_APPLICABLE'::character varying"),
    ('rehab_plans', 'phase_blueprint_key', 'ALTER TABLE rehab_plans ADD COLUMN IF NOT EXISTS phase_blueprint_key character varying(64)'),
    ('rehab_plans', 'provider_used', 'ALTER TABLE rehab_plans ADD COLUMN IF NOT EXISTS provider_used character varying(50)'),
    ('rehab_plans', 'requires_review', 'ALTER TABLE rehab_plans ADD COLUMN IF NOT EXISTS requires_review boolean DEFAULT false'),
    ('rehab_plans', 'reviewed_at', 'ALTER TABLE rehab_plans ADD COLUMN IF NOT EXISTS reviewed_at timestamp with time zone'),
    ('rehab_plans', 'reviewed_by_id', 'ALTER TABLE rehab_plans ADD COLUMN IF NOT EXISTS reviewed_by_id integer'),
    ('rehab_plans', 'specialty_detected', 'ALTER TABLE rehab_plans ADD COLUMN IF NOT EXISTS specialty_detected character varying(50)'),
    ('safety_rules', 'change_reason', 'ALTER TABLE safety_rules ADD COLUMN IF NOT EXISTS change_reason text'),
    ('safety_rules', 'previous_revision_id', 'ALTER TABLE safety_rules ADD COLUMN IF NOT EXISTS previous_revision_id integer'),
    ('safety_rules', 'revision', 'ALTER TABLE safety_rules ADD COLUMN IF NOT EXISTS revision integer DEFAULT 1 NOT NULL'),
    ('safety_rules', 'text_ru', 'ALTER TABLE safety_rules ADD COLUMN IF NOT EXISTS text_ru jsonb'),
    ('safety_rules', 'text_uz', 'ALTER TABLE safety_rules ADD COLUMN IF NOT EXISTS text_uz jsonb'),
    ('safety_rules', 'updated_by', 'ALTER TABLE safety_rules ADD COLUMN IF NOT EXISTS updated_by integer'),
    ('universal_assessments', 'assessed_at', 'ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS assessed_at timestamp with time zone DEFAULT now()'),
    ('universal_assessments', 'assessment_context', 'ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS assessment_context character varying(50)'),
    ('universal_assessments', 'assessor_id', 'ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS assessor_id integer'),
    ('universal_assessments', 'interpretation', 'ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS interpretation character varying(100)'),
    ('universal_assessments', 'item_responses', 'ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS item_responses json'),
    ('universal_assessments', 'max_possible_score', 'ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS max_possible_score double precision'),
    ('universal_assessments', 'percentage_score', 'ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS percentage_score double precision'),
    ('universal_assessments', 'plan_id', 'ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS plan_id integer'),
    ('universal_assessments', 'scale_type', 'ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS scale_type character varying(50) NOT NULL'),
    ('universal_assessments', 'scale_version', 'ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS scale_version character varying(20)'),
    ('universal_assessments', 'subscale_scores', 'ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS subscale_scores json'),
    ('universal_assessments', 'total_score', 'ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS total_score double precision NOT NULL'),
    ('baseline_assessments', 'doctor_id', 'ALTER TABLE baseline_assessments ADD CONSTRAINT baseline_assessments_doctor_id_fkey FOREIGN KEY (doctor_id) REFERENCES users(id)'),
    ('patients', 'doctor_id', 'ALTER TABLE patients ADD CONSTRAINT patients_doctor_id_fkey FOREIGN KEY (doctor_id) REFERENCES users(id) ON DELETE SET NULL'),
    ('progress_snapshots', 'created_by', 'ALTER TABLE progress_snapshots ADD CONSTRAINT progress_snapshots_created_by_fkey FOREIGN KEY (created_by) REFERENCES users(id)'),
    ('safety_rules', 'previous_revision_id', 'ALTER TABLE safety_rules ADD CONSTRAINT safety_rules_previous_revision_id_fkey FOREIGN KEY (previous_revision_id) REFERENCES safety_rules(id) ON DELETE SET NULL'),
    ('safety_rules', 'updated_by', 'ALTER TABLE safety_rules ADD CONSTRAINT safety_rules_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES users(id) ON DELETE SET NULL'),
    ('universal_assessments', 'assessor_id', 'ALTER TABLE universal_assessments ADD CONSTRAINT universal_assessments_assessor_id_fkey FOREIGN KEY (assessor_id) REFERENCES users(id) ON DELETE SET NULL'),
    ('universal_assessments', 'plan_id', 'ALTER TABLE universal_assessments ADD CONSTRAINT universal_assessments_plan_id_fkey FOREIGN KEY (plan_id) REFERENCES rehab_plans(id) ON DELETE SET NULL'),
    ('rehab_plans', 'monitoring_validation_status', 'CREATE INDEX ix_rehab_plans_monitoring_val ON rehab_plans USING btree (monitoring_validation_status)'),
    ('rehab_plans', 'requires_review', 'CREATE INDEX ix_plans_review ON rehab_plans USING btree (requires_review) WHERE (requires_review = true)'),
    ('universal_assessments', 'scale_type', 'CREATE INDEX ix_universal_assessments_scale_type ON universal_assessments USING btree (scale_type)'),
)


def downgrade() -> None:
    conn = op.get_bind()
    if conn.dialect.name != "postgresql":
        return
    restored: set[tuple[str, str]] = set()
    for table, column, statement in _FROZEN_COLUMNS:
        if " ADD COLUMN " in statement:
            if not inspect(conn).has_table(table) or _column_exists(conn, table, column):
                continue
            if statement.endswith(" NOT NULL") and " DEFAULT " not in statement and conn.execute(
                text(f'SELECT 1 FROM "{table}" LIMIT 1')
            ).first() is not None:
                # The upgrade dropped this NOT NULL column only from an empty
                # table; rows written since have no value for it.
                statement = statement[: -len(" NOT NULL")]
            op.execute(statement)
            restored.add((table, column))
        elif (table, column) in restored:
            op.execute(statement)
