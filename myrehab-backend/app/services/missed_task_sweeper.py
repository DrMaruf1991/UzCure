"""Missed-task sweeper — marks overdue daily tasks as 'missed'.

Daily tasks are created 'pending' and flipped to 'completed' when the patient
logs them. Nothing previously transitioned an overdue task to 'missed', so the
non-adherence detector had no missed rows to act on. This sweeper closes that
gap: once a task's scheduled_date has passed and it is still 'pending' (never
completed), it is marked 'missed'. Idempotent — only flips pending→missed, never
touches completed/skipped/already-missed rows.

Runs on an interval (registered in background_scheduler). NEVER blocks anything;
all failures are logged, never propagated.
"""

import logging
from datetime import datetime

from zoneinfo import ZoneInfo

from app.core.db_thread import off_the_loop
from app.db.database import SessionLocal

logger = logging.getLogger(__name__)

# Clinic-local timezone for day accounting (matches the medication jobs).
LOCAL_TZ = ZoneInfo("Asia/Tashkent")


def sweep_missed_tasks_sync() -> int:
    """Mark overdue pending tasks as 'missed'. Returns the number flipped.

    A task is overdue when its scheduled_date is strictly before today's local
    date and its status is still 'pending'. Completed, skipped, and already-missed
    tasks are left untouched, so re-running is a no-op.
    """
    from sqlalchemy import update

    from app.models.daily_task import DailyTask

    db = SessionLocal()
    flipped = 0
    try:
        today_local = datetime.now(LOCAL_TZ).date()
        result = db.execute(
            update(DailyTask)
            .where(
                DailyTask.scheduled_date < today_local,
                DailyTask.status == "pending",
            )
            .values(status="missed")
        )
        flipped = int(result.rowcount or 0)
        db.commit()
        if flipped:
            logger.info("[CRON-SWEEP] Marked %s overdue task(s) as missed.", flipped)
    except Exception as exc:  # pragma: no cover - defensive
        db.rollback()
        logger.error("[CRON-SWEEP] sweep_missed_tasks failed: %s", exc)
    finally:
        db.close()
    return flipped


@off_the_loop
def missed_task_sweeper_job() -> None:
    """The scheduler's entry point. It called the sync sweep from a coroutine,
    so the UPDATE and COMMIT ran on the event loop; it now runs in a thread."""
    try:
        sweep_missed_tasks_sync()
    except Exception as exc:  # pragma: no cover - defensive
        logger.error("[CRON-SWEEP] missed_task_sweeper_job failed: %s", exc)
