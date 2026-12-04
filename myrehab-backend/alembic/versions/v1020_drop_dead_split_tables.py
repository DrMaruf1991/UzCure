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


def downgrade() -> None:
    # The dropped tables held only a stale, unread, redundant copy of rehab_plans;
    # the dropped columns were superseded (dose / doctors table). Recreating empty
    # structures would restore no data and reintroduce the very drift this removes,
    # so downgrade is intentionally a no-op (parallels v1014 / v1019).
    pass
