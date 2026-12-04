"""Missed-dose notifier — counterpart to medication_reminder_job.

Runs on an interval. Collects every dose slot whose intake window has CLOSED
today (now > slot + GRACE) with no intake logged, GROUPS them per (patient,
slot), and emits a SINGLE `medication_missed` Notification per slot — listing
how many meds were missed — instead of one nudge per drug. A patient on 20
morning meds gets one "you missed 20 doses at 08:00" nudge, not 20 pushes.

For each missed slot it also emits ONE combined `patient_doses_missed`
notification to the patient's doctor (per patient+slot, never one-per-drug).

One notification per (patient, slot, day) is enforced for both targets, so the
cadence only controls latency, never duplicates. Timing is config driven
(`MED_DOSE_GRACE_MIN`).

NEVER blocks plan generation. All failures logged, never propagated.
"""

import logging
from collections import defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.db_thread import db_in_thread, db_in_thread_released
from app.db.database import SessionLocal

logger = logging.getLogger(__name__)

# Clinic-local timezone for dose-slot accounting (no per-clinic TZ yet).
LOCAL_TZ = ZoneInfo("Asia/Tashkent")


async def missed_dose_notifier_job() -> None:
    """Emit one grouped nudge per slot whose window closed today with no intake."""
    from sqlalchemy import func

    from app.models.medication_intake_log import MedicationIntakeLog
    from app.models.notification import Notification
    from app.models.patient import Patient
    from app.models.patient_medication import PatientMedication
    from app.models.user import User
    from app.services.medication_schedule import (
        DOSE_GRACE_MIN,
        medication_slots_on,
        slot_to_datetime,
    )
    from app.services.notification_router import notify_async

    now_local = datetime.now(LOCAL_TZ)
    today_local = now_local.date()
    logger.info("[CRON-MISSED] dose-slot scan start local=%s", now_local.isoformat())

    db = SessionLocal()
    sent = 0

    def closed_slots():
        """Patients and users by id, and missed drugs per slot now closed."""
        meds = db.query(PatientMedication).filter(PatientMedication.is_active.is_(True)).all()
        # Batch the patient lookup once (this job runs every 30 min).
        patient_ids = {m.patient_id for m in meds}
        patients = (
            {p.id: p for p in db.query(Patient).filter(Patient.id.in_(patient_ids)).all()}
            if patient_ids
            else {}
        )
        # User names are needed only for the doctor-facing notification body.
        user_ids = {p.user_id for p in patients.values() if p.user_id}
        users = (
            {u.id: u for u in db.query(User).filter(User.id.in_(user_ids)).all()}
            if user_ids
            else {}
        )

        # Collect missed drug names grouped by (patient_id, slot) so each slot
        # collapses to a single nudge regardless of how many meds it carries.
        missed: dict[tuple[int, str], list[str]] = defaultdict(list)
        for med in meds:
            patient = patients.get(med.patient_id)
            if not patient or not patient.user_id:
                continue
            for slot in medication_slots_on(med, today_local):
                target = slot_to_datetime(slot, today_local)
                window_end = target + timedelta(minutes=DOSE_GRACE_MIN)
                # Only nudge once the intake window has fully elapsed today.
                if now_local <= window_end:
                    continue
                already_taken = (
                    db.query(MedicationIntakeLog)
                    .filter(
                        MedicationIntakeLog.medication_id == med.id,
                        MedicationIntakeLog.intake_date == today_local,
                        MedicationIntakeLog.slot == slot,
                    )
                    .first()
                )
                if already_taken:
                    continue
                missed[(med.patient_id, slot)].append(med.drug_name or "")
        return patients, users, missed

    # Every thirty minutes on the application's event loop: the reads and the
    # commit run in the threadpool, and notify_async stages and commits there
    # before it pushes.
    try:
        patients, users, missed = await db_in_thread_released(db, closed_slots)

        for (patient_id, slot), drug_names in missed.items():
            patient = patients.get(patient_id)
            if not patient or not patient.user_id:
                continue
            try:
                ref_type = f"medication_missed_slot:{slot}"
                # Dedup per (patient, slot, day) — NOT per med — so a slot fires
                # at most once a day no matter how many drugs it holds.
                already_sent = await db_in_thread_released(
                    db,
                    lambda: (
                        db.query(Notification)
                        .filter(
                            Notification.user_id == patient.user_id,
                            Notification.notification_type == "medication_missed",
                            Notification.reference_type == ref_type,
                            func.date(func.timezone(str(LOCAL_TZ), Notification.created_at))
                            == today_local,
                        )
                        .first()
                    ),
                )
                if already_sent:
                    continue

                if len(drug_names) == 1:
                    template_key = "medication_missed"
                    params = {"drug_name": drug_names[0], "dose": "", "slot": slot}
                else:
                    template_key = "medication_missed_grouped"
                    params = {"count": len(drug_names), "slot": slot}

                await notify_async(
                    db,
                    "medication_missed",
                    patient_id=patient_id,
                    template_key=template_key,
                    template_params=params,
                    reference_type=ref_type,
                    reference_id=patient_id,
                )
                sent += 1

                # One combined nudge to the doctor per (patient, slot, day).
                doc_ref_type = f"patient_doses_missed_slot:{slot}"
                doc_already = await db_in_thread_released(
                    db,
                    lambda: (
                        db.query(Notification)
                        .filter(
                            Notification.notification_type == "patient_doses_missed",
                            Notification.reference_type == doc_ref_type,
                            Notification.reference_id == patient_id,
                            func.date(func.timezone(str(LOCAL_TZ), Notification.created_at))
                            == today_local,
                        )
                        .first()
                    ),
                )
                if doc_already:
                    continue
                user = users.get(patient.user_id)
                patient_name = (getattr(user, "full_name", None) or "").strip() or f"#{patient_id}"
                await notify_async(
                    db,
                    "patient_doses_missed",
                    patient_id=patient_id,
                    template_key="patient_doses_missed",
                    template_params={
                        "patient_name": patient_name,
                        "count": len(drug_names),
                        "slot": slot,
                    },
                    reference_type=doc_ref_type,
                    reference_id=patient_id,
                    dedup_ref_key=f"{patient_id}:{slot}",
                )
            except Exception as inner:  # noqa: BLE001
                logger.warning(
                    "[CRON-MISSED] slot nudge failed patient=%s slot=%s: %s",
                    patient_id,
                    slot,
                    inner,
                )
        if sent:
            await db_in_thread(db.commit)
        logger.info("[CRON-MISSED] missed-dose grouped nudges sent=%d", sent)
    except Exception as exc:  # noqa: BLE001
        await db_in_thread(db.rollback)
        logger.error("[CRON-MISSED] missed_dose_notifier_job failed: %s", exc)
    finally:
        await db_in_thread(db.close)
