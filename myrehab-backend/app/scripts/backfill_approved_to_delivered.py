"""
Backfill: promote currently-visible 'approved' plans to 'delivered'.

CUTOVER SCRIPT — RUN ONCE at the deploy of Sprint 5 (Design 1 deliver-gate).

Before this cutover, approve wrote the plan as is_current_version=true and
'approved' was (wrongly) included in the patient-visible status set, so an
approved plan was already visible to the patient. After the cutover, only
PATIENT_VISIBLE_STATUSES (delivered/active/paused/completed) are visible —
'approved' is no longer. Without this backfill, every plan a patient is
currently looking at that still sits in 'approved' state would silently
disappear at deploy.

This script finds plans that are status='approved' AND is_current_version=true
(i.e. the ones a patient can currently see under the old rules) and marks them
status='delivered' with a delivered_at timestamp, so the patient keeps the plan
they already have. is_current_version is left untouched (already true).

Idempotent: a second run finds nothing (those rows are now 'delivered').
Tenant-agnostic: scans all clinics. No PHI is read or printed — only ids/counts.

Usage:
    python -m app.scripts.backfill_approved_to_delivered            # dry-run
    python -m app.scripts.backfill_approved_to_delivered --apply    # commit
"""

import argparse
import logging
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from sqlalchemy import text  # noqa: E402

from app.db.database import SessionLocal  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("backfill_approved_to_delivered")


def run(apply: bool) -> int:
    db = SessionLocal()
    try:
        candidates = db.execute(
            text(
                """
                SELECT id, clinic_id
                  FROM rehab_plans
                 WHERE status = 'approved'
                   AND is_current_version = true
                 ORDER BY id
                """
            )
        ).fetchall()
        logger.info(
            "Found %d approved+current plans to promote to delivered (apply=%s)",
            len(candidates),
            apply,
        )
        # ids only — never any PHI.
        logger.info("Plan ids: %s", [int(r[0]) for r in candidates])

        if not candidates:
            logger.info("Nothing to backfill. Already-idempotent (no-op).")
            return 0

        if not apply:
            logger.info("DRY-RUN: no rows written. Re-run with --apply to commit.")
            return 0

        now = datetime.now(timezone.utc)
        result = db.execute(
            text(
                """
                UPDATE rehab_plans
                   SET status = 'delivered',
                       delivered_at = COALESCE(delivered_at, :now),
                       updated_at = :now
                 WHERE status = 'approved'
                   AND is_current_version = true
                """
            ),
            {"now": now},
        )
        db.commit()
        logger.info("Promoted %d plans to 'delivered'.", result.rowcount or 0)
        return 0
    except Exception:
        db.rollback()
        logger.exception("Backfill failed; rolled back.")
        return 1
    finally:
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Promote approved+current plans to delivered (Sprint 5 cutover)."
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Commit the change. Without this flag the script is a dry-run.",
    )
    args = parser.parse_args()
    return run(apply=args.apply)


if __name__ == "__main__":
    raise SystemExit(main())
