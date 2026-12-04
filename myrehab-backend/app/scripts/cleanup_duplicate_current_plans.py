"""
Cleanup duplicate `is_current_version=true` rows in `rehab_plans`.

Invariant: at most one current plan per (patient_id, clinic_id) partition.

This script repairs legacy data where multiple plans share
`is_current_version=true` for the same patient/clinic pair. The chosen
survivor is the row with the highest `id` (auto-increment monotonic — the
latest inserted). All other duplicates in the partition are demoted to
`is_current_version=false`.

The script is fully driven by current DB state — no hardcoded ids, no
patient lists. Safe to re-run; subsequent invocations report 0 rows touched.

Pair this with migration `vNNN_rehab_plans_one_current_per_patient_clinic`
which adds the partial unique index — run this BEFORE that migration.

Usage:
    python -m app.scripts.cleanup_duplicate_current_plans            # dry-run
    python -m app.scripts.cleanup_duplicate_current_plans --apply    # commit
"""

import argparse
import logging
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from sqlalchemy import text  # noqa: E402

from app.db.database import SessionLocal  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("cleanup_duplicate_current_plans")


AUDIT_SQL = """
SELECT
    patient_id,
    clinic_id,
    COUNT(*) AS current_count,
    MAX(id)  AS keep_id,
    ARRAY_AGG(id ORDER BY id) AS all_ids
FROM rehab_plans
WHERE is_current_version = TRUE
GROUP BY patient_id, clinic_id
HAVING COUNT(*) > 1
ORDER BY current_count DESC, patient_id
"""

CLEANUP_SQL = """
WITH winners AS (
    SELECT MAX(id) AS keep_id
    FROM rehab_plans
    WHERE is_current_version = TRUE
    GROUP BY patient_id, clinic_id
)
UPDATE rehab_plans
SET is_current_version = FALSE
WHERE is_current_version = TRUE
  AND id NOT IN (SELECT keep_id FROM winners)
"""


def run(apply: bool) -> int:
    db = SessionLocal()
    try:
        # Fresh DB: rehab_plans is created by a later migration. This script
        # runs in start.sh BEFORE `alembic upgrade`, so on a first deploy the
        # table does not exist yet — skip rather than crash the boot sequence.
        if db.execute(text("SELECT to_regclass('rehab_plans')")).scalar() is None:
            logger.info("rehab_plans table absent (fresh DB) — nothing to clean.")
            return 0

        rows = db.execute(text(AUDIT_SQL)).all()
        if not rows:
            logger.info("No partitions with duplicate is_current_version=true. Nothing to clean.")
            return 0

        total_demoted = 0
        for r in rows:
            partition = f"patient_id={r.patient_id} clinic_id={r.clinic_id}"
            demote_count = r.current_count - 1
            total_demoted += demote_count
            logger.info(
                "%s: %d current → keep id=%d, demote %d (ids=%s)",
                partition,
                r.current_count,
                r.keep_id,
                demote_count,
                r.all_ids,
            )

        if not apply:
            logger.info(
                "Dry-run: would demote %d rows total. Re-run with --apply to commit.", total_demoted
            )
            return total_demoted

        result = db.execute(text(CLEANUP_SQL))
        db.commit()
        logger.info("Demoted %d rows.", result.rowcount)
        return result.rowcount
    finally:
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Commit changes (default: dry-run).")
    args = parser.parse_args()
    run(apply=args.apply)
    return 0


if __name__ == "__main__":
    sys.exit(main())
