"""
Backfill DailyTask.clinic_id from Patient.clinic_id.

Older daily_tasks rows shipped before the clinic_id column was wired up, so
some rows still carry NULL clinic_id. The API endpoints used to defend with a
permissive `(DailyTask.clinic_id == clinic_id) | (DailyTask.clinic_id.is_(None))`
filter, which leaks NULL rows across clinic boundaries — a real cross-clinic
read once two clinics share a patient_id collision.

This script repairs the orphan rows in one batched UPDATE so that the strict
filter (clinic_id equality, no IS NULL fallback) can ship safely. Run BEFORE
deploying the strict-filter app code.

Usage:
    python -m app.scripts.backfill_daily_task_clinic_id            # dry-run, counts only
    python -m app.scripts.backfill_daily_task_clinic_id --apply    # commit

Idempotent. Safe to re-run; subsequent invocations report 0 rows touched.
"""

import argparse
import logging
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from sqlalchemy import text  # noqa: E402

from app.db.database import SessionLocal  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("backfill_daily_task_clinic_id")


def run(apply: bool) -> int:
    db = SessionLocal()
    try:
        null_count = (
            db.execute(text("SELECT COUNT(*) FROM daily_tasks WHERE clinic_id IS NULL")).scalar()
            or 0
        )
        logger.info("daily_tasks rows with NULL clinic_id: %d", null_count)

        if null_count == 0:
            logger.info("Nothing to backfill.")
            return 0

        # PostgreSQL UPDATE ... FROM. Single round-trip; the row count drives
        # the report.
        if not apply:
            logger.info(
                "Dry-run: would set clinic_id on %d rows from patients.clinic_id", null_count
            )
            return null_count

        result = db.execute(
            text(
                """
                UPDATE daily_tasks AS dt
                SET clinic_id = p.clinic_id
                FROM patients AS p
                WHERE dt.patient_id = p.id
                  AND dt.clinic_id IS NULL
                  AND p.clinic_id IS NOT NULL
                """
            )
        )
        updated = result.rowcount or 0
        db.commit()
        logger.info("Backfilled clinic_id on %d rows", updated)

        remaining = (
            db.execute(text("SELECT COUNT(*) FROM daily_tasks WHERE clinic_id IS NULL")).scalar()
            or 0
        )
        if remaining:
            logger.warning(
                "%d rows still NULL after backfill (likely orphaned patient_id). "
                "Investigate before tightening filters.",
                remaining,
            )
        return updated
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Commit changes. Without this flag the script runs in dry-run mode.",
    )
    args = parser.parse_args()
    run(apply=args.apply)


if __name__ == "__main__":
    main()
