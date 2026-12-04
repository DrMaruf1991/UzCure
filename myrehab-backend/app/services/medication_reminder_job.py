"""Medication reminder job v2 — dose-slot model.

Runs every 5 minutes. Each dose slot has two reminder phases, both GROUPED
per (patient, slot) into a single notification (never one-per-drug):
  - "soon"  fires once in [slot - LEAD, slot)        → "doses due soon"
  - "due"   fires once in [slot, slot + GRACE]       → "take now"
Past slot + GRACE the missed-dose job takes over. A patient on 20 morning
meds gets one "soon" + one "now" nudge, not 40 pushes.

The slot model lives on `PatientMedication.dose_times` (ARRAY[HH:MM]).
Doctor edits propagate immediately — no separate schedule table. One
notification per (patient, slot, phase, day) is enforced. Timing is config
driven (`MED_REMINDER_LEAD_MIN`, `MED_DOSE_GRACE_MIN`).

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


async def medication_reminder_job() -> None:
    """Emit one grouped reminder per slot per phase (soon / due)."""
    from sqlalchemy import func

    from app.models.medication_intake_log import MedicationIntakeLog
    from app.models.notification import Notification
    from app.models.patient import Patient
    from app.models.patient_medication import PatientMedication
    from app.services.medication_schedule import (
        DOSE_GRACE_MIN,
        REMINDER_LEAD_MIN,
        medication_slots_on,
        slot_to_datetime,
    )
    from app.services.notification_router import notify_async

    now_local = datetime.now(LOCAL_TZ)
    today_local = now_local.date()
    logger.info("[CRON-MED] dose-slot scan start local=%s", now_local.isoformat())

    db = SessionLocal()
    sent = 0

    def open_slots():
        """Active patients by id, and not-taken meds grouped per open slot."""
        meds = db.query(PatientMedication).filter(PatientMedication.is_active.is_(True)).all()
        # Batch the patient lookup once instead of one query per med (this job
        # runs every 5 min, so the per-med N+1 was the bulk of its query load).
        patient_ids = {m.patient_id for m in meds}
        patients = (
            {p.id: p for p in db.query(Patient).filter(Patient.id.in_(patient_ids)).all()}
            if patient_ids
            else {}
        )

        # Collect not-taken meds grouped by (patient_id, slot, phase) so each
        # open slot collapses to a single reminder per phase. Phase is decided
        # by now vs slot (same for every med in the slot).
        groups: dict[tuple[int, str, str], list[tuple[str, str]]] = defaultdict(list)
        for med in meds:
            patient = patients.get(med.patient_id)
            if not patient or not patient.user_id:
                continue
            for slot in medication_slots_on(med, today_local):
                target = slot_to_datetime(slot, today_local)
                lead_start = target - timedelta(minutes=REMINDER_LEAD_MIN)
                due_end = target + timedelta(minutes=DOSE_GRACE_MIN)
                if now_local < lead_start or now_local > due_end:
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
                phase = "soon" if now_local < target else "due"
                groups[(med.patient_id, slot, phase)].append((med.drug_name or "", med.dose or ""))
        return patients, groups

    # Every five minutes on the application's event loop: the reads and the
    # commit run in the threadpool, and notify_async stages and commits there
    # before it pushes.
    try:
        patients, groups = await db_in_thread_released(db, open_slots)

        for (patient_id, slot, phase), items in groups.items():
            patient = patients.get(patient_id)
            if not patient or not patient.user_id:
                continue
            try:
                ref_type = (
                    f"medication_slot_soon:{slot}" if phase == "soon" else f"medication_slot:{slot}"
                )
                # Dedup per (patient, slot, phase, day) — NOT per med.
                already_sent = await db_in_thread_released(
                    db,
                    lambda: (
                        db.query(Notification)
                        .filter(
                            Notification.user_id == patient.user_id,
                            Notification.notification_type == "medication_reminder",
                            Notification.reference_type == ref_type,
                            func.date(func.timezone(str(LOCAL_TZ), Notification.created_at))
                            == today_local,
                        )
                        .first()
                    ),
                )
                if already_sent:
                    continue

                from app.services.notification_templates import render

                if len(items) == 1:
                    drug_name, dose = items[0]
                    template_key = (
                        "medication_reminder_soon" if phase == "soon" else "medication_reminder"
                    )
                    params = {"drug_name": drug_name, "dose": dose, "slot": slot}
                    fallback_title = drug_name or "Medication"
                else:
                    template_key = (
                        "medication_reminder_soon_grouped"
                        if phase == "soon"
                        else "medication_reminder_grouped"
                    )
                    params = {"count": len(items), "slot": slot}
                    fallback_title = "Medications"

                title, body = render(
                    template_key,
                    "en",
                    params,
                    fallback_title=fallback_title,
                    fallback_body="",
                )

                await notify_async(
                    db,
                    "medication_reminder",
                    patient_id=patient_id,
                    title=title[:200],
                    body=body,
                    reference_type=ref_type,
                    reference_id=patient_id,
                    template_key=template_key,
                    template_params=params,
                )
                sent += 1
            except Exception as inner:  # noqa: BLE001
                logger.warning(
                    "[CRON-MED] slot reminder failed patient=%s slot=%s phase=%s: %s",
                    patient_id,
                    slot,
                    phase,
                    inner,
                )
        if sent:
            await db_in_thread(db.commit)
        logger.info("[CRON-MED] dose-slot grouped reminders sent=%d", sent)
    except Exception as exc:  # noqa: BLE001
        await db_in_thread(db.rollback)
        logger.error("[CRON-MED] medication_reminder_job failed: %s", exc)
    finally:
        await db_in_thread(db.close)
