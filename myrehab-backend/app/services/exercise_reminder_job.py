"""Patient-chosen daily nudge times — exercises and the morning check-in.

Unlike medications, exercises have NO take-window: a patient picks up to two
convenient times of day (`notification_preferences.exercise_reminder_time_1/2`)
and gets ONE grouped reminder at each, listing how many exercises are still
unfinished today. Completion stays open all day; these only control WHEN the
nudge fires. The first slot says "you have N exercises", the second "N still
left".

The morning check-in nudge (`checkin_reminder_time`, v1103) rides along rather
than getting a job of its own: identical cadence, identical prefs scan,
identical one-row-per-(patient, slot, day) guard. A fourth near-identical
scanner would be three more places for the guard to drift. It asks for the
daily self-report and is suppressed once today's check-in is submitted —
the same test `GET /api/checkin/today` answers with, so the reminder can never
contradict what the app is showing.

Runs every 15 minutes. One reminder per (patient, slot, day) is enforced, so
the cadence only controls latency. Exercise slots reuse the `task_reminder`
routing rule and the check-in uses `checkin_reminder`; both respect the
patient's toggles + quiet hours.

NEVER blocks anything. All failures logged, never propagated.
"""

import logging
from datetime import date as _date, datetime, time as _time
from typing import Optional
from zoneinfo import ZoneInfo

from app.core.db_thread import db_in_thread, db_in_thread_released
from app.db.database import SessionLocal

logger = logging.getLogger(__name__)

# Patient-local timezone for nudge-time accounting (no per-clinic TZ yet).
LOCAL_TZ = ZoneInfo("Asia/Tashkent")


def _sent_today(
    db,
    user_id: int,
    notification_type: str,
    reference_type: str,
    today_local: _date,
) -> bool:
    """Whether this exact slot already fired for this patient today.

    The single guard behind every slot in this module. It was inline in the
    exercise loop; the check-in needs the identical question, and two copies of
    a "did we already nudge" test is how a patient ends up nudged twice.
    """
    from sqlalchemy import func

    from app.models.notification import Notification

    return (
        db.query(Notification)
        .filter(
            Notification.user_id == user_id,
            Notification.notification_type == notification_type,
            Notification.reference_type == reference_type,
            func.date(func.timezone(str(LOCAL_TZ), Notification.created_at)) == today_local,
        )
        .first()
        is not None
    )


def _checked_in_today(db, patient_id: int, today_local: _date) -> bool:
    """Whether the patient submitted today's check-in — the same predicate as
    `GET /api/checkin/today`'s `has_checked_in`, so the push can never contradict
    what the app is showing."""
    from app.services.daily_log_repo import checkin_submitted

    return checkin_submitted(db, patient_id, today_local)


async def exercise_reminder_job() -> None:
    """Emit one nudge per configured slot whose patient-local time has passed."""
    from sqlalchemy import func, or_

    from app.models.daily_task import DailyTask
    from app.models.notification import NotificationPreference
    from app.models.patient import Patient
    from app.services.notification_router import notify_async

    now_local = datetime.now(LOCAL_TZ)
    today_local = now_local.date()
    now_time = now_local.time()
    logger.info("[CRON-EXR] reminder scan start local=%s", now_local.isoformat())

    db = SessionLocal()
    sent = 0

    def configured():
        """Preferences with a nudge time, and their patients by user id."""
        prefs = (
            db.query(NotificationPreference)
            .filter(
                or_(
                    NotificationPreference.exercise_reminder_time_1.isnot(None),
                    NotificationPreference.exercise_reminder_time_2.isnot(None),
                    NotificationPreference.checkin_reminder_time.isnot(None),
                )
            )
            .all()
        )
        user_ids = [p.user_id for p in prefs if p.user_id]
        patients = (
            {p.user_id: p for p in db.query(Patient).filter(Patient.user_id.in_(user_ids)).all()}
            if user_ids
            else {}
        )
        return prefs, patients

    def owed(pref, patient):
        """`(check-in due, exercises remaining, [(template, slot ref) due])`."""
        # ── morning check-in ───────────────────────────────────
        # Decided BEFORE the exercise block on purpose: that block
        # short-circuits on `remaining == 0`, and a patient with
        # nothing left to do today still owes a check-in.
        checkin_time: Optional[_time] = pref.checkin_reminder_time
        checkin = bool(
            checkin_time
            and now_time >= checkin_time
            and not _checked_in_today(db, patient.id, today_local)
            and not _sent_today(
                db, pref.user_id, "checkin_reminder", "checkin_reminder", today_local
            )
        )

        # ── exercises ──────────────────────────────────────────
        remaining = (
            db.query(func.count(DailyTask.id))
            .filter(
                DailyTask.patient_id == patient.id,
                DailyTask.scheduled_date == today_local,
                DailyTask.completed_at.is_(None),
            )
            .scalar()
            or 0
        )
        due_slots = []
        if remaining:
            slots = (
                (1, pref.exercise_reminder_time_1, "exercise_reminder"),
                (2, pref.exercise_reminder_time_2, "exercise_reminder_remaining"),
            )
            for idx, slot_time, template_key in slots:
                if not slot_time or now_time < slot_time:
                    continue
                ref_type = f"exercise_reminder_slot{idx}"
                if not _sent_today(db, pref.user_id, "task_reminder", ref_type, today_local):
                    due_slots.append((template_key, ref_type))
        return checkin, remaining, due_slots

    # Every fifteen minutes on the application's event loop: the reads and
    # the commit run in the threadpool, and notify_async stages and commits
    # there before it pushes.
    try:
        prefs, patients = await db_in_thread_released(db, configured)
        if not prefs:
            return

        for pref in prefs:
            patient = patients.get(pref.user_id)
            if not patient:
                continue
            try:
                checkin, remaining, due_slots = await db_in_thread_released(
                    db, lambda: owed(pref, patient)
                )
                if checkin:
                    await notify_async(
                        db,
                        "checkin_reminder",
                        patient_id=patient.id,
                        template_key="checkin_reminder",
                        reference_type="checkin_reminder",
                        reference_id=patient.id,
                    )
                    sent += 1

                for template_key, ref_type in due_slots:
                    await notify_async(
                        db,
                        "task_reminder",
                        patient_id=patient.id,
                        template_key=template_key,
                        template_params={"count": remaining},
                        reference_type=ref_type,
                        reference_id=patient.id,
                    )
                    sent += 1
            except Exception as inner:  # noqa: BLE001
                logger.warning("[CRON-EXR] nudge failed user=%s: %s", pref.user_id, inner)
        if sent:
            await db_in_thread(db.commit)
        logger.info("[CRON-EXR] reminders sent=%d", sent)
    except Exception as exc:  # noqa: BLE001
        await db_in_thread(db.rollback)
        logger.error("[CRON-EXR] exercise_reminder_job failed: %s", exc)
    finally:
        await db_in_thread(db.close)


async def exercise_missed_doctor_job() -> None:
    """End-of-day: one combined nudge to the doctor per patient with unfinished
    exercises today. Runs once daily (≈21:00 patient-local). One row per
    (patient, day) is enforced."""
    from sqlalchemy import func

    from app.models.daily_task import DailyTask
    from app.models.notification import Notification
    from app.models.patient import Patient
    from app.models.user import User
    from app.services.notification_router import notify_async

    now_local = datetime.now(LOCAL_TZ)
    today_local = now_local.date()
    logger.info("[CRON-EXR-DOC] end-of-day exercise scan local=%s", now_local.isoformat())

    db = SessionLocal()
    sent = 0

    def unfinished():
        """Per-patient unfinished counts today, their patients and users."""
        rows = (
            db.query(DailyTask.patient_id, func.count(DailyTask.id))
            .filter(
                DailyTask.scheduled_date == today_local,
                DailyTask.completed_at.is_(None),
            )
            .group_by(DailyTask.patient_id)
            .all()
        )
        if not rows:
            return rows, {}, {}
        patient_ids = [pid for pid, _ in rows]
        patients = {p.id: p for p in db.query(Patient).filter(Patient.id.in_(patient_ids)).all()}
        user_ids = [p.user_id for p in patients.values() if p.user_id]
        users = (
            {u.id: u for u in db.query(User).filter(User.id.in_(user_ids)).all()}
            if user_ids
            else {}
        )
        return rows, patients, users

    # Daily on the application's event loop: the reads and the commit run in
    # the threadpool, and notify_async stages and commits there before it
    # pushes.
    try:
        rows, patients, users = await db_in_thread_released(db, unfinished)
        if not rows:
            return

        for patient_id, remaining in rows:
            if not remaining:
                continue
            patient = patients.get(patient_id)
            if not patient:
                continue
            try:
                ref_type = "patient_exercises_missed_day"
                already_sent = await db_in_thread_released(
                    db,
                    lambda: (
                        db.query(Notification)
                        .filter(
                            Notification.notification_type == "patient_exercises_missed",
                            Notification.reference_type == ref_type,
                            Notification.reference_id == patient_id,
                            func.date(func.timezone(str(LOCAL_TZ), Notification.created_at))
                            == today_local,
                        )
                        .first()
                    ),
                )
                if already_sent:
                    continue
                user = users.get(patient.user_id)
                patient_name = (getattr(user, "full_name", None) or "").strip() or f"#{patient_id}"
                await notify_async(
                    db,
                    "patient_exercises_missed",
                    patient_id=patient_id,
                    template_key="patient_exercises_missed",
                    template_params={"patient_name": patient_name, "count": int(remaining)},
                    reference_type=ref_type,
                    reference_id=patient_id,
                    dedup_ref_key=f"{patient_id}:{today_local.isoformat()}",
                )
                sent += 1
            except Exception as inner:  # noqa: BLE001
                logger.warning(
                    "[CRON-EXR-DOC] doctor nudge failed patient=%s: %s", patient_id, inner
                )
        if sent:
            await db_in_thread(db.commit)
        logger.info("[CRON-EXR-DOC] end-of-day doctor nudges sent=%d", sent)
    except Exception as exc:  # noqa: BLE001
        await db_in_thread(db.rollback)
        logger.error("[CRON-EXR-DOC] exercise_missed_doctor_job failed: %s", exc)
    finally:
        await db_in_thread(db.close)
