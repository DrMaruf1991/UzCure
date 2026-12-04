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


def downgrade() -> None:
    # These columns were orphaned (never populated by application code or any
    # migration) prior to removal; downgrade intentionally does not recreate
    # them. This parallels the v1014 normalize migration's documented no-op
    # downgrade -- recreating empty dead columns would restore no data and only
    # reintroduce the drift this migration removes.
    pass
