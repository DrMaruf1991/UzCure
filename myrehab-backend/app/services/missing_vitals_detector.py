"""Missing-vitals detector — alerts the care team + caregiver when a patient
with an active plan has logged no vital-sign reading today.

Runs once near end of day. For every active doctor↔patient relationship, if the
patient has an active (delivered/approved) plan but no PatientVitalSign row dated
today (clinic-local), emit a single `vitals_missing` event. The notification
router fans that event out to the doctor AND every caregiver with alerts enabled
(routing rule `vitals_missing`: target=doctor, caregiver=True).

Universal by design: it does not hardcode which vital each condition needs — the
signal is simply "no reading logged today", which applies to any monitored
patient. One alert per (patient, day) is enforced so the cadence only controls
latency, never duplicates.

NEVER blocks anything. All failures logged, never propagated.
"""

import logging
from datetime import datetime, timedelta, timezone

from zoneinfo import ZoneInfo

from app.core.db_thread import db_in_thread, db_in_thread_released
from app.db.database import SessionLocal

logger = logging.getLogger(__name__)

LOCAL_TZ = ZoneInfo("Asia/Tashkent")

# Plan statuses that mean the patient is actively on a plan and expected to log.
_ACTIVE_PLAN_STATUSES = ("active", "approved", "delivered", "APPROVED", "DELIVERED")


async def missing_vitals_detector_job() -> None:
    """Emit one `vitals_missing` alert per active patient with no reading today."""
    from app.models.doctor_patient import DoctorPatient, active_assignment_filter
    from app.models.patient import Patient
    from app.models.rehab_plan import RehabPlan
    from app.models.patient_vital_sign import PatientVitalSign
    from app.models.notification import Notification
    from app.services.notification_router import notify_async

    logger.info(f"[CRON-VITALS] missing_vitals_detector at {datetime.now(timezone.utc)}")
    db = SessionLocal()
    fired = 0
    now_local = datetime.now(LOCAL_TZ)
    today_local = now_local.date()
    # Clinic-local day bounds expressed in UTC, for portable timestamp filters.
    day_start_local = datetime.combine(today_local, datetime.min.time(), tzinfo=LOCAL_TZ)
    day_start_utc = day_start_local.astimezone(timezone.utc)
    day_end_utc = (day_start_local + timedelta(days=1)).astimezone(timezone.utc)

    def check(rel):
        """`("skip" | "already" | "alert", patient name)` for this patient
        today. Runs in the threadpool: the scheduler runs this job on the
        event loop."""
        # Patient must have an active plan to be "expected to log".
        has_active_plan = (
            db.query(RehabPlan.id)
            .filter(
                RehabPlan.patient_id == rel.patient_id,
                RehabPlan.status.in_(_ACTIVE_PLAN_STATUSES),
            )
            .first()
            is not None
        )
        if not has_active_plan:
            return "skip", None

        # Did the patient log ANY vital reading today (clinic-local)?
        # Portable across SQLite/Postgres: compare recorded_at against the
        # clinic-local day's UTC bounds rather than a DB timezone() call.
        logged_today = (
            db.query(PatientVitalSign.id)
            .filter(
                PatientVitalSign.patient_id == rel.patient_id,
                PatientVitalSign.recorded_at >= day_start_utc,
                PatientVitalSign.recorded_at < day_end_utc,
            )
            .first()
            is not None
        )
        if logged_today:
            return "skip", None

        # Dedup: one vitals_missing notification per (patient, day).
        already = (
            db.query(Notification.id)
            .filter(
                Notification.notification_type == "vitals_missing",
                Notification.reference_type == "patient",
                Notification.reference_id == rel.patient_id,
                Notification.created_at >= day_start_utc,
                Notification.created_at < day_end_utc,
            )
            .first()
        )
        if already:
            return "already", None

        patient = db.query(Patient).filter(Patient.id == rel.patient_id).first()
        patient_label = f"Patient #{rel.patient_id}"
        if patient and patient.user_id:
            from app.models.user import User

            u = db.query(User).filter(User.id == patient.user_id).first()
            if u and getattr(u, "full_name", None):
                patient_label = u.full_name
        return "alert", patient_label

    try:
        relations = await db_in_thread_released(
            db, lambda: db.query(DoctorPatient).filter(active_assignment_filter()).all()
        )
        seen_patients: set[int] = set()
        for rel in relations:
            try:
                # One alert per patient per run even if multiple doctors are linked.
                if rel.patient_id in seen_patients:
                    continue

                verdict, patient_label = await db_in_thread_released(db, lambda: check(rel))
                if verdict == "skip":
                    continue
                if verdict == "already":
                    seen_patients.add(rel.patient_id)
                    continue

                await notify_async(
                    db,
                    "vitals_missing",
                    doctor_user_id=rel.doctor_id,
                    patient_id=rel.patient_id,
                    template_key="vitals_missing",
                    template_params={
                        "patient_id": rel.patient_id,
                        "patient_name": patient_label,
                    },
                    title="No vitals logged today",
                    body=f"{patient_label} has not logged a vital-sign reading today.",
                    severity="high",
                    reference_type="patient",
                    reference_id=rel.patient_id,
                    dedup_ref_key=f"patient:{rel.patient_id}",
                )
                seen_patients.add(rel.patient_id)
                fired += 1
            except Exception as exc:
                logger.error(f"[CRON-VITALS] missing_vitals flush failed for rel {rel.id}: {exc}")

        logger.info(f"[CRON-VITALS] missing_vitals: {fired} alerts fired")
    except Exception as exc:
        logger.error(f"[CRON-VITALS] missing_vitals_detector_job failed: {exc}")
    finally:
        await db_in_thread(db.close)
