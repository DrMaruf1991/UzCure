"""Collapse legacy per-drug notification spam + drop empty system chat bubbles.

Before the grouped-notification fix, medication_reminder / medication_missed
fired ONE row per drug per slot (dedup keyed on reference_id=med.id), so a
patient on 20 morning meds accrued 20 rows per slot per day. And a doctor
event (e.g. plan_requires_review) with empty rendered text was injected into
the patient chat as a blank system bubble.

This one-off repairs existing rows so prod matches the new behaviour:
  1. For medication_reminder + medication_missed, keep the NEWEST row per
     (user_id, notification_type, reference_type, local day) and delete the
     rest — collapsing the per-drug fan-out to one row per slot/day.
  2. Delete empty-content system messages from the chat.

Idempotent. Safe to re-run (subsequent runs report 0).

Usage:
    python -m app.scripts.cleanup_legacy_notification_spam            # dry-run
    python -m app.scripts.cleanup_legacy_notification_spam --apply    # commit
"""

import argparse
import logging
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from sqlalchemy import text  # noqa: E402

from app.db.database import SessionLocal  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("cleanup_legacy_notification_spam")

LOCAL_TZ = "Asia/Tashkent"

# Keep the newest row per (user, type, reference_type, local-day); delete the
# rest. Covers the per-drug fan-out that shared one reference_type per slot.
_COLLAPSE_SQL = """
WITH ranked AS (
    SELECT id,
           ROW_NUMBER() OVER (
               PARTITION BY user_id, notification_type, reference_type,
                            (timezone(:tz, created_at))::date
               ORDER BY id DESC
           ) AS rn
    FROM notifications
    WHERE notification_type IN ('medication_reminder', 'medication_missed')
)
DELETE FROM notifications
WHERE id IN (SELECT id FROM ranked WHERE rn > 1)
"""

_EMPTY_SYSTEM_MSG_SQL = """
DELETE FROM messages
WHERE message_type = 'SYSTEM'
  AND btrim(coalesce(content, '')) = ''
"""


def _count(db, sql: str) -> int:
    # Wrap a DELETE as a SELECT COUNT for the dry-run estimate.
    if "ranked AS" in sql:
        cnt = """
        WITH ranked AS (
            SELECT id, ROW_NUMBER() OVER (
                PARTITION BY user_id, notification_type, reference_type,
                             (timezone(:tz, created_at))::date
                ORDER BY id DESC) AS rn
            FROM notifications
            WHERE notification_type IN ('medication_reminder', 'medication_missed')
        )
        SELECT count(*) FROM ranked WHERE rn > 1
        """
        return db.execute(text(cnt), {"tz": LOCAL_TZ}).scalar() or 0
    return (
        db.execute(
            text(
                "SELECT count(*) FROM messages WHERE message_type='SYSTEM' "
                "AND btrim(coalesce(content,''))=''"
            )
        ).scalar()
        or 0
    )


def run(apply: bool) -> None:
    db = SessionLocal()
    try:
        dup = _count(db, _COLLAPSE_SQL)
        empty = _count(db, _EMPTY_SYSTEM_MSG_SQL)
        logger.info("duplicate medication notifications to collapse: %d", dup)
        logger.info("empty system chat messages to delete: %d", empty)

        if not apply:
            logger.info("Dry-run — no changes. Re-run with --apply to commit.")
            return

        r1 = db.execute(text(_COLLAPSE_SQL), {"tz": LOCAL_TZ})
        r2 = db.execute(text(_EMPTY_SYSTEM_MSG_SQL))
        db.commit()
        logger.info(
            "Deleted %d duplicate notifications, %d empty system messages",
            r1.rowcount or 0,
            r2.rowcount or 0,
        )
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Commit (default: dry-run).")
    args = parser.parse_args()
    run(apply=args.apply)


if __name__ == "__main__":
    main()
