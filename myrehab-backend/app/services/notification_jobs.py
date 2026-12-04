"""
Notification Scheduler Jobs v1.0
=================================
All background notification jobs for UzCure.
Added to APScheduler via background_scheduler.py.

SAFETY: Every job is wrapped in try/except with db.close() in finally.
NEVER raises — failures are logged, never propagated.
NEVER touches plan generation tables for write.

Created: 2026-03-22
"""

import logging
from datetime import datetime, time as dt_time, timedelta, timezone
from functools import partial

from app.db.database import SessionLocal
from app.core.clinic_time import clinic_today
from app.core.db_thread import (
    db_in_fresh_session,
    db_in_thread,
    db_in_thread_released,
    off_the_loop,
)
from app.core.language_utils import normalize_language
from app.services.notification_router import (
    notify_async,
)

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════════
# JOB 1: DAILY TASK REMINDER (Patient)
# Wires dead send_task_reminder() — runs AFTER daily_task_generation_job
# ═══════════════════════════════════════════════════════════════════════
async def daily_task_reminder_job():
    """Send push notification to all patients who have tasks today."""
    logger.info(f"[CRON-NOTIF] Starting daily task reminders at {datetime.now(timezone.utc)}")
    db = SessionLocal()
    sent = 0
    errors = 0
    try:
        from app.models.daily_task import DailyTask
        from app.models.patient import Patient
        from sqlalchemy import func

        today = clinic_today()

        def due_today():
            # Get patients with tasks today (grouped)
            patient_task_counts = (
                db.query(DailyTask.patient_id, func.count(DailyTask.id))
                .filter(DailyTask.scheduled_date == today, DailyTask.status == "pending")
                .group_by(DailyTask.patient_id)
                .all()
            )

            # Batch-load the patients once (was a per-patient query -> N+1).
            patient_ids = [pid for pid, _ in patient_task_counts]
            patients_by_id = (
                {p.id: p for p in db.query(Patient).filter(Patient.id.in_(patient_ids)).all()}
                if patient_ids
                else {}
            )
            return patient_task_counts, patients_by_id

        # In the threadpool: the scheduler runs this on the event loop.
        patient_task_counts, patients_by_id = await db_in_thread_released(db, due_today)

        for patient_id, task_count in patient_task_counts:
            try:
                patient = patients_by_id.get(patient_id)
                if not patient or not patient.user_id:
                    continue

                await notify_async(
                    db,
                    "task_reminder",
                    patient_id=patient_id,
                    template_key="task_reminder_with_count",
                    template_params={"count": task_count},
                )
                sent += 1
            except Exception as e:
                errors += 1
                logger.error(f"[CRON-NOTIF] Task reminder failed for patient {patient_id}: {e}")

        logger.info(f"[CRON-NOTIF] Task reminders: {sent} sent, {errors} errors")
    except Exception as e:
        logger.error(f"[CRON-NOTIF] daily_task_reminder_job failed: {e}")
    finally:
        await db_in_thread(db.close)


# ═══════════════════════════════════════════════════════════════════════
# JOB 2: EDUCATION MICRO-LEARNING (Patient)
# Sends daily education tip based on patient's active plan condition
# ═══════════════════════════════════════════════════════════════════════

# ═══════════════════════════════════════════════════════════════════════
# Legacy static clinical notifications are withheld. Patient advice must
# originate in the retrieved-evidence plan and clinician review.
# ═══════════════════════════════════════════════════════════════════════




async def education_micro_learning_job():
    """No static clinical advice without patient-specific evidence and review."""
    logger.info("[CRON-NOTIF] education_micro_learning_job skipped: reviewed patient evidence required")
    return {"sent": 0, "reason": "patient_evidence_review_required"}


def _plans_and_patients(db):
    """Active current plans, and their patients by id (one batched read)."""
    from app.models.patient import Patient

    plans = _active_current_plans(db)
    patient_ids = {p.patient_id for p in plans}
    patients = (
        {p.id: p for p in db.query(Patient).filter(Patient.id.in_(patient_ids)).all()}
        if patient_ids
        else {}
    )
    return plans, patients




# ═══════════════════════════════════════════════════════════════════════
# JOB 3: ADHERENCE NUDGE (Patient + Caregiver)
# Detects missed sessions and sends encouragement
# ═══════════════════════════════════════════════════════════════════════
async def adherence_nudge_job():
    """Check for patients who missed yesterday's session and nudge them."""
    logger.info(f"[CRON-NOTIF] Starting adherence nudge at {datetime.now(timezone.utc)}")
    db = SessionLocal()
    sent = 0
    try:
        from app.models.daily_task import DailyTask
        from app.models.patient import Patient
        from app.models.rehab_plan import RehabPlan
        from sqlalchemy import func

        yesterday = clinic_today() - timedelta(days=1)

        def candidates():
            # Patients with tasks yesterday that have 0 completions
            patients_with_tasks = (
                db.query(DailyTask.patient_id)
                .filter(DailyTask.scheduled_date == yesterday)
                .group_by(DailyTask.patient_id)
                .all()
            )

            # Batch-load everything the per-patient loop needs (was 3 queries per
            # patient -> N+1): yesterday's completed-task counts, the patients, and
            # the set of patients holding an active/approved plan.
            candidate_ids = [pid for (pid,) in patients_with_tasks]
            completed_by_patient = (
                dict(
                    db.query(DailyTask.patient_id, func.count(DailyTask.id))
                    .filter(
                        DailyTask.patient_id.in_(candidate_ids),
                        DailyTask.scheduled_date == yesterday,
                        DailyTask.status == "completed",
                    )
                    .group_by(DailyTask.patient_id)
                    .all()
                )
                if candidate_ids
                else {}
            )
            patients_by_id = (
                {p.id: p for p in db.query(Patient).filter(Patient.id.in_(candidate_ids)).all()}
                if candidate_ids
                else {}
            )
            active_plan_patient_ids = (
                {
                    pid
                    for (pid,) in db.query(RehabPlan.patient_id)
                    .filter(
                        RehabPlan.patient_id.in_(candidate_ids),
                        RehabPlan.status.in_(["active", "approved"]),
                    )
                    .all()
                }
                if candidate_ids
                else set()
            )
            return (
                patients_with_tasks,
                completed_by_patient,
                patients_by_id,
                active_plan_patient_ids,
            )

        # In the threadpool: the scheduler runs this on the event loop.
        (
            patients_with_tasks,
            completed_by_patient,
            patients_by_id,
            active_plan_patient_ids,
        ) = await db_in_thread_released(db, candidates)

        for (patient_id,) in patients_with_tasks:
            try:
                if completed_by_patient.get(patient_id, 0) > 0:
                    continue  # They did at least something

                patient = patients_by_id.get(patient_id)
                if not patient or not patient.user_id:
                    continue

                if patient_id not in active_plan_patient_ids:
                    continue

                await notify_async(
                    db,
                    "adherence_nudge",
                    patient_id=patient_id,
                    template_key="resume_reminder",
                    template_params={},
                )
                sent += 1
            except Exception as e:
                logger.error(f"[CRON-NOTIF] Adherence nudge failed for patient {patient_id}: {e}")

        logger.info(f"[CRON-NOTIF] Adherence nudges: {sent} sent")
    except Exception as e:
        logger.error(f"[CRON-NOTIF] adherence_nudge_job failed: {e}")
    finally:
        await db_in_thread(db.close)


# ═══════════════════════════════════════════════════════════════════════
# JOB 4: PLAN EXPIRATION REMINDER (Patient + Doctor)
# Checks plan_expiration table for upcoming and expired plans
# ═══════════════════════════════════════════════════════════════════════
async def plan_expiration_reminder_job():
    """Send reminders for plans expiring within 7 days and expired plans."""
    logger.info(f"[CRON-NOTIF] Starting plan expiration check at {datetime.now(timezone.utc)}")
    db = SessionLocal()
    sent = 0
    try:
        from app.models.plan_expiration import PlanExpiration
        from app.models.patient import Patient
        from app.models.user import User

        now = datetime.now(timezone.utc)
        week_ahead = now + timedelta(days=7)

        def patient_name(patient_id):
            """`(patient has a user, display name)`. Runs in the threadpool:
            the scheduler runs this job on the event loop."""
            patient = db.query(Patient).filter(Patient.id == patient_id).first()
            name = f"Patient #{patient_id}"
            if patient and patient.user_id:
                user = db.query(User).filter(User.id == patient.user_id).first()
                if user and getattr(user, "full_name", None):
                    name = user.full_name
            return bool(patient and patient.user_id), name

        # Expiring within 7 days, reminder not yet sent
        expiring_soon = await db_in_thread_released(
            db,
            lambda: (
                db.query(PlanExpiration)
                .filter(
                    PlanExpiration.expires_at <= week_ahead,
                    PlanExpiration.expires_at > now,
                    PlanExpiration.reminder_sent_at.is_(None),
                )
                .all()
            ),
        )

        for pe in expiring_soon:
            try:
                has_user, _pname = await db_in_thread_released(
                    db, partial(patient_name, pe.patient_id)
                )
                if not has_user:
                    continue

                days_left = (pe.expires_at - now).days

                await notify_async(
                    db,
                    "plan_expiring",
                    patient_id=pe.patient_id,
                    template_key="plan_expiring_patient",
                    template_params={"days_left": days_left},
                )

                # Also notify doctor — consolidated follow_up_reminder
                # (status="expiring" routes to the new doctor inbox).
                await notify_async(
                    db,
                    "follow_up_reminder",
                    patient_id=pe.patient_id,
                    template_key="follow_up_reminder",
                    template_params={
                        "patient_id": pe.patient_id,
                        "patient_name": _pname,
                        "status": "expiring",
                        "days_left": days_left,
                    },
                )

                pe.reminder_sent_at = now
                sent += 1
            except Exception as e:
                logger.error(
                    f"[CRON-NOTIF] Expiration reminder failed for patient {pe.patient_id}: {e}"
                )

        # Already expired, notification not yet sent
        expired = await db_in_thread_released(
            db,
            lambda: (
                db.query(PlanExpiration)
                .filter(
                    PlanExpiration.expires_at <= now,
                    PlanExpiration.expired_notification_sent == False,
                )
                .all()
            ),
        )

        for pe in expired:
            try:
                _, _exp_pname = await db_in_thread_released(
                    db, partial(patient_name, pe.patient_id)
                )
                await notify_async(
                    db,
                    "follow_up_reminder",
                    patient_id=pe.patient_id,
                    template_key="follow_up_reminder",
                    template_params={
                        "patient_id": pe.patient_id,
                        "patient_name": _exp_pname,
                        "status": "expired",
                        "days_left": 0,
                    },
                    severity="high",
                )
                pe.expired_notification_sent = True
                sent += 1
            except Exception as e:
                logger.error(
                    f"[CRON-NOTIF] Expired notification failed for patient {pe.patient_id}: {e}"
                )

        await db_in_thread(db.commit)
        logger.info(f"[CRON-NOTIF] Plan expiration: {sent} notifications sent")
    except Exception as e:
        await db_in_thread(db.rollback)
        logger.error(f"[CRON-NOTIF] plan_expiration_reminder_job failed: {e}")
    finally:
        await db_in_thread(db.close)


# ═══════════════════════════════════════════════════════════════════════
# JOB 5: FEAR REASSURANCE (Patient)
# For chronic pain / kinesiophobia patients — PNE-based messages
# ═══════════════════════════════════════════════════════════════════════
# Fear reassurance content: read from eb_content DB table (content_type='fear_reassurance')
# Seed data via: python -m app.seeds.seed_eb_content


async def fear_reassurance_job():
    """No static clinical advice without patient-specific evidence and review."""
    logger.info("[CRON-NOTIF] fear_reassurance_job skipped: reviewed patient evidence required")
    return {"sent": 0, "reason": "patient_evidence_review_required"}


# ═══════════════════════════════════════════════════════════════════════
# JOB 6: DOCTOR OUTCOME MONITORING (Doctor)
# Requires an individually prescribed clinician monitoring policy.
# ═══════════════════════════════════════════════════════════════════════
async def doctor_outcome_monitoring_job():
    """Fail closed until patient-specific clinician monitoring rules are persisted."""
    logger.info("[CRON-NOTIF] Outcome monitoring skipped: clinician policy required")


# ═══════════════════════════════════════════════════════════════════════
# JOB 7: DOCUMENTATION COMPLETENESS CHECK (Doctor)
# Alerts doctors about incomplete patient documentation
# ═══════════════════════════════════════════════════════════════════════
async def documentation_check_job():
    """Check for incomplete documentation and alert doctors."""
    logger.info(f"[CRON-NOTIF] Starting documentation check at {datetime.now(timezone.utc)}")
    db = SessionLocal()
    sent = 0
    try:
        from app.models.rehab_plan import RehabPlan
        from app.models.notification import Notification

        # Find approved plans without doctor notes / rationale. Reads run in the
        # threadpool: the scheduler runs this on the event loop.
        plans = await db_in_thread_released(
            db,
            lambda: (
                db.query(RehabPlan)
                .filter(
                    RehabPlan.status.in_(["active", "approved"]),
                    RehabPlan.is_current_version == True,
                )
                .all()
            ),
        )

        for plan in plans:
            try:
                issues = []
                if not getattr(plan, "notes", None):
                    issues.append("missing clinical notes")
                if not getattr(plan, "is_approved", False):
                    issues.append("plan not formally approved")

                if not issues:
                    continue

                # Don't re-alert within 7 days
                week_ago = datetime.now(timezone.utc) - timedelta(days=7)
                recent = await db_in_thread_released(
                    db,
                    lambda: (
                        db.query(Notification)
                        .filter(
                            Notification.notification_type == "documentation_incomplete",
                            Notification.created_at >= week_ago,
                            Notification.template_params["patient_id"].astext
                            == str(plan.patient_id),
                        )
                        .first()
                    ),
                )
                if recent:
                    continue

                await notify_async(
                    db,
                    "documentation_incomplete",
                    patient_id=plan.patient_id,
                    template_key="documentation_incomplete",
                    template_params={
                        "plan_id": plan.id,
                        "issues": ", ".join(issues),
                    },
                )
                sent += 1
            except Exception as e:
                logger.error(f"[CRON-NOTIF] Doc check failed for plan {plan.id}: {e}")

        logger.info(f"[CRON-NOTIF] Documentation check: {sent} alerts created")
    except Exception as e:
        logger.error(f"[CRON-NOTIF] documentation_check_job failed: {e}")
    finally:
        await db_in_thread(db.close)


# ═══════════════════════════════════════════════════════════════════════
# JOB 8: EB EVIDENCE INGESTION (Weekly)
# Fetches new evidence from PubMed for all specialties
# Populates eb_evidence_store — the EXTERNAL EVIDENCE LAYER
# ═══════════════════════════════════════════════════════════════════════
async def eb_evidence_ingestion_job():
    """Weekly PubMed evidence ingestion for doctor EB feed."""
    logger.info(f"[CRON-NOTIF] Starting EB evidence ingestion at {datetime.now(timezone.utc)}")
    db = SessionLocal()
    try:
        from app.services.eb_ingestion_service import EBIngestionService

        service = EBIngestionService(db)
        results = await service.ingest_all_specialties()

        total_ingested = sum(r.get("ingested", 0) for r in results.values())
        total_errors = sum(r.get("errors", 0) for r in results.values())

        logger.info(
            f"[CRON-NOTIF] EB ingestion complete: "
            f"{len(results)} specialties, {total_ingested} new articles, {total_errors} errors"
        )
    except Exception as e:
        logger.error(f"[CRON-NOTIF] eb_evidence_ingestion_job failed: {e}")
    finally:
        await db_in_thread(db.close)


# ═══════════════════════════════════════════════════════════════════════
# JOB 10: DOCTOR JOURNAL FEED INGESTION (Weekly)
# Populates the personal DoctorJournalFeed (Tab 1) for each doctor
# using PubMedService
# ═══════════════════════════════════════════════════════════════════════
def _declared_subspecialties(db, doctor_id: int) -> list:
    """The subspecialties this doctor declared, or []."""
    try:
        from app.models.eb_notification import DoctorEBPreferences

        prefs = (
            db.query(DoctorEBPreferences).filter(DoctorEBPreferences.doctor_id == doctor_id).first()
        )
        if not prefs:
            return []
        return [s for s in (prefs.subspecialties or []) if isinstance(s, str) and s.strip()]
    except Exception:  # noqa: BLE001 - preferences must never block ingestion
        return []


def copy_feed_to_doctors(
    db, source_doctor_id: int, target_doctor_ids: list, limit: int = 10
) -> int:
    """Give every doctor in a specialty group the articles fetched once for it.

    The article, its appraisal and its three translations are properties of the
    PAPER, not of the reader — so re-deriving them per doctor spends an LLM
    call to produce identical text. Only the join row differs, and per-doctor
    state (is_read, read_at, is_saved) starts clean for each recipient.

    Skips a (doctor, pmid) that already exists, so a re-run cannot duplicate.
    Returns the number of rows written.
    """
    from app.models.doctor_journal_feed import DoctorJournalFeed

    if not target_doctor_ids:
        return 0

    source_rows = (
        db.query(DoctorJournalFeed)
        .filter(DoctorJournalFeed.doctor_id == source_doctor_id)
        .order_by(DoctorJournalFeed.created_at.desc())
        .limit(limit)
        .all()
    )
    if not source_rows:
        return 0

    pmids = [r.source_pmid for r in source_rows if r.source_pmid]
    existing = set()
    if pmids:
        for did, pmid in (
            db.query(DoctorJournalFeed.doctor_id, DoctorJournalFeed.source_pmid)
            .filter(
                DoctorJournalFeed.doctor_id.in_(target_doctor_ids),
                DoctorJournalFeed.source_pmid.in_(pmids),
            )
            .all()
        ):
            existing.add((did, pmid))

    # Columns that describe the PAPER. Deliberately excludes id, doctor_id,
    # created_at and the per-reader state.
    carried = [
        c.name
        for c in DoctorJournalFeed.__table__.columns
        if c.name not in {"id", "doctor_id", "created_at", "is_read", "read_at", "is_saved"}
    ]

    written = 0
    for target_id in target_doctor_ids:
        for row in source_rows:
            if (target_id, row.source_pmid) in existing:
                continue
            clone = DoctorJournalFeed(
                doctor_id=target_id,
                is_read=False,
                is_saved=False,
                **{name: getattr(row, name) for name in carried},
            )
            db.add(clone)
            written += 1
    if written:
        db.commit()
    return written


async def doctor_journal_feed_ingestion_job(
    doctor_id: int | None = None,
    specialty_override: str | None = None,
    max_results: int = 10,
) -> dict:
    """Ingest PubMed articles directly into DoctorJournalFeed for Tab 1.

    Returns a SUMMARY. It used to return None and swallow every error, so the
    only evidence a run had happened was a log line — and the only evidence it
    had used the right query was none at all. The per-doctor reports carry the
    resolved specialty, the domain it expanded to, the societies included and
    the exact PubMed term, so a caller can assert on what ran.

    `doctor_id` scopes the run to one doctor; `specialty_override` searches as
    if that doctor held a different specialty, which is how a cardiology or
    radiology feed can be proven on demand without editing anyone's profile.
    Both are used by the cron trigger endpoint; the scheduled run passes
    neither and behaves exactly as before.
    """
    logger.info(
        f"[CRON-NOTIF] Starting Doctor Journal Feed ingestion at {datetime.now(timezone.utc)} "
        f"doctor_id={doctor_id} specialty_override={specialty_override!r}"
    )
    db = SessionLocal()
    ingested_total = 0
    errors = 0
    reports: list[dict] = []
    try:
        from app.models.doctor import Doctor
        from app.services.myhub_scope import specialty_scope
        from app.workers.education_news_worker import fetch_pubmed_for_doctor

        # FAN OUT BY SPECIALTY, NOT BY DOCTOR.
        #
        # This looped over every doctor and ran a full PubMed search plus a
        # per-article LLM translation for each one. At 5,000 enrolled doctors
        # that is 5,000 NCBI searches and ~50,000 LLM calls per run — far past
        # NCBI's rate limit and the token budget, and almost entirely
        # redundant: thousands of doctors share a few dozen specialties, and
        # the ARTICLES FOR A SPECIALTY ARE THE SAME FOR EVERY DOCTOR WHO HOLDS
        # IT. Only the row that links an article to a doctor differs.
        #
        # Grouping by the resolved search key makes the expensive half O(number
        # of distinct specialties) instead of O(doctors). The first doctor in
        # each group pays for the search and the translation; the rest are
        # served by copy_feed_to_doctor, which is inserts only.
        # Plain (id, specialty) pairs, not rows: a rollback inside
        # fetch_pubmed_for_doctor expires every row in the session, and reading
        # one afterwards would refresh it on the event loop.
        def _doctors_and_groups():
            q = db.query(
                Doctor.id, Doctor.specialty, Doctor.specialty_status, Doctor.subspecialties
            )
            if doctor_id is not None:
                q = q.filter(Doctor.id == doctor_id)
            # MyHub shows a doctor only content in a CONFIRMED specialty
            # (app/services/myhub_scope.py). A doctor without one was grouped under the
            # placeholder and PubMed was searched for the literal "unspecified".
            # An explicit specialty_override is the operator proving a feed on demand.
            doctors = [d for d in q.all() if specialty_override or specialty_scope(d) is not None]
            groups: dict[tuple, list] = {}
            for doctor in doctors:
                spec = (specialty_override or doctor.specialty or "").strip().lower()
                subs = tuple(sorted(_declared_subspecialties(db, doctor.id)))
                groups.setdefault((spec, subs), []).append(doctor)
            return doctors, groups

        doctors, groups = await db_in_thread_released(db, _doctors_and_groups)

        logger.info(
            "[CRON-NOTIF] journal feed: %d doctors -> %d distinct specialty groups",
            len(doctors),
            len(groups),
        )

        for (spec, subs), members in groups.items():
            leader = members[0]
            try:
                # 10 articles max per run per group to stay within rate limits
                report = await fetch_pubmed_for_doctor(
                    db,
                    leader.id,
                    specialty_override or leader.specialty,
                    max_results=max_results,
                    subspecialties=list(subs) or None,
                )
                report["group_size"] = len(members)
                # Everyone else in the group gets the same articles, copied.
                if len(members) > 1:
                    copied = await db_in_thread_released(
                        db,
                        lambda: copy_feed_to_doctors(
                            db, leader.id, [m.id for m in members[1:]], limit=max_results
                        ),
                    )
                    report["copied_to"] = copied
                reports.append(report)
                ingested_total += int(report.get("ingested") or 0)
                if report.get("error"):
                    errors += 1
            except Exception as e:
                logger.exception("[CRON-NOTIF] Journal Feed fetch failed for specialty %s", spec)
                errors += 1
                reports.append(
                    {"specialty": spec, "group_size": len(members), "error": type(e).__name__}
                )

        logger.info(
            f"[CRON-NOTIF] Doctor Journal Feed ingestion complete: {ingested_total} new articles, {errors} errors"
        )
        return {
            "doctors": len(doctors),
            "ingested": ingested_total,
            "errors": errors,
            # True only if EVERY report is free of a rehabilitation clause.
            "any_rehab_restricted": any(r.get("rehab_restricted") for r in reports),
            "reports": reports,
        }
    except Exception as e:
        logger.error(f"[CRON-NOTIF] doctor_journal_feed_ingestion_job failed: {e}")
        return {
            "doctors": 0,
            "ingested": ingested_total,
            "errors": errors + 1,
            "error": type(e).__name__,
            "reports": reports,
        }
    finally:
        await db_in_thread(db.close)


# ═══════════════════════════════════════════════════════════════════════
# JOB 11: DOCTOR BOARD PREP GENERATION (Twice Daily)
# Generates clinical vignette questions for Board Prep Engine (Tab 2)
# ═══════════════════════════════════════════════════════════════════════
async def doctor_board_prep_generation_job(session_type: str = "morning_session"):
    """Generate adaptive board prep questions for all active doctors."""
    logger.info(
        f"[CRON-NOTIF] Starting Board Prep Generation ({session_type}) at {datetime.now(timezone.utc)}"
    )
    db = SessionLocal()
    generated_total = 0
    errors = 0
    try:
        from app.models.doctor import Doctor
        from app.services.board_prep_generation_service import BoardPrepGenerationService

        service = BoardPrepGenerationService()
        # Plain ids, read in the threadpool: generate_session rolls back on
        # failure, which expires every row, and reading one would refresh it on
        # the event loop the scheduler runs this job on.
        doctor_ids = await db_in_thread_released(
            db,
            lambda: [
                doctor_id
                for (doctor_id,) in db.query(Doctor.id).filter(
                    Doctor.is_verified == True,  # noqa: E712
                    # Questions are written for the doctor's specialty; without a
                    # confirmed one they would be generated for the placeholder and
                    # never shown (MyHub scope, app/services/myhub_scope.py).
                    Doctor.specialty_status == "verified",
                )
            ],
        )

        for doctor_id in doctor_ids:
            try:
                questions = await service.generate_session(db, doctor_id, session_type)
                generated_total += len(questions)
            except Exception as e:
                logger.error(
                    f"[CRON-NOTIF] Board Prep generation failed for doctor {doctor_id}: {e}"
                )
                errors += 1

        logger.info(
            f"[CRON-NOTIF] Board Prep generation complete: {generated_total} new questions, {errors} errors"
        )
    except Exception as e:
        logger.error(f"[CRON-NOTIF] doctor_board_prep_generation_job failed: {e}")
    finally:
        await db_in_thread(db.close)


# ═══════════════════════════════════════════════════════════════════════
# JOB 14: DOCTOR CLINICAL CASE GENERATION (Weekly Sunday + twice-weekly)
# Generates new clinical cases for Doctor Education Tab 3
# ═══════════════════════════════════════════════════════════════════════
def _specialties_in_use(db) -> list[str]:
    """The specialties DOCTORS ACTUALLY HOLD, not a hardcoded list.

    Cases were generated for whatever `generate_weekly_cases` defaulted to,
    which was "general" — so every case in production carried
    specialty="general" and a cardiologist was shown general-medicine items.
    Reading the roster means a clinic of cardiologists gets cardiology items
    without anyone maintaining a list.

    Preference-level specialty wins over the profile default, and declared
    subspecialties are included, because those are what the doctor chose.
    """
    from app.models.doctor import Doctor
    from app.models.eb_notification import DoctorEBPreferences

    found: dict[str, None] = {}
    try:
        for (spec,) in db.query(Doctor.specialty).distinct():
            if spec and spec.strip() and spec.strip().lower() != "unspecified":
                found.setdefault(spec.strip().lower(), None)
        for prefs in db.query(DoctorEBPreferences).all():
            if prefs.specialty and prefs.specialty.strip():
                found.setdefault(prefs.specialty.strip().lower(), None)
            for sub in prefs.subspecialties or []:
                if isinstance(sub, str) and sub.strip():
                    found.setdefault(sub.strip().lower(), None)
    except Exception as exc:  # noqa: BLE001 - roster lookup must never block generation
        logger.warning("[CRON-NOTIF] specialty roster lookup failed: %s", type(exc).__name__)
    # "general" remains as a floor so a brand-new clinic with no declared
    # specialty still gets cases, rather than an empty tab.
    found.setdefault("general", None)
    return list(found)


async def doctor_clinical_case_generation_job(
    mode: str = "weekly", specialty: str | None = None
) -> dict:
    """
    Generate clinical cases for the specialties doctors actually hold.

    mode="weekly"  → full generation (case_of_week + puzzles + dilemmas)
    mode="puzzles" → add fresh diagnostic puzzles only (twice-weekly refresh)

    `specialty` restricts the run to one, which is how a generated item can be
    proven against production without waiting for the weekly cron.

    Returns a summary. It used to return None and swallow every error, so the
    only evidence of a run was a log line.
    """
    logger.info(
        f"[CRON-NOTIF] Starting clinical case generation (mode={mode}) at {datetime.now(timezone.utc)}"
    )
    db = SessionLocal()
    created_total = 0
    errors = 0
    created_by_specialty: dict[str, int] = {}
    failures: list[dict] = []
    try:
        from app.services.clinical_case_generation_service import (
            ClinicalCaseGenerationService,
        )

        service = ClinicalCaseGenerationService()

        targets = (
            [specialty]
            if specialty
            else await db_in_thread_released(db, lambda: _specialties_in_use(db))
        )
        logger.info("[CRON-NOTIF] case generation targets: %s", targets)

        for target in targets:
            try:
                if mode == "weekly":
                    cases = await service.generate_weekly_cases(db, specialty=target)
                else:
                    cases = await service.generate_diagnostic_puzzles(db, specialty=target, count=1)
                created_total += len(cases)
                created_by_specialty[target] = len(cases)
                # Per-ITEM failures live on the service, not in the return
                # value. Without this a run where every item failed reported
                # created=0 errors=0, identical to having nothing to do.
                for problem in getattr(service, "last_run_problems", []) or []:
                    failures.append({"specialty": target, **problem})
            except Exception as e:
                # Record WHY, not just that it failed. `created=0 errors=1` is
                # unactionable: it cost a deploy cycle and a fruitless log tail
                # to learn nothing. The reason belongs in the response.
                logger.exception("[CRON-NOTIF] case generation failed for %s", target)
                failures.append(
                    {
                        "specialty": target,
                        "error": type(e).__name__,
                        "detail": str(e)[:400],
                    }
                )
                errors += 1

        logger.info(
            f"[CRON-NOTIF] Clinical case generation complete: {created_total} new cases, {errors} errors"
        )
        return {
            "mode": mode,
            "targets": targets,
            "created": created_total,
            "by_specialty": created_by_specialty,
            "errors": errors,
            "failures": failures,
        }
    except Exception as e:
        logger.error(f"[CRON-NOTIF] doctor_clinical_case_generation_job failed: {e}")
        return {
            "mode": mode,
            "created": created_total,
            "errors": errors + 1,
            "error": type(e).__name__,
        }
    finally:
        await db_in_thread(db.close)


# ═══════════════════════════════════════════════════════════════════════
# JOB 15: CME EVENTS STATUS REFRESH (Weekly Sunday 01:00)
# Updates event status based on dates, deactivates past events
# ═══════════════════════════════════════════════════════════════════════
@off_the_loop
def cme_events_refresh_job():
    """Refresh CME event statuses based on current date."""
    logger.info(f"[CRON-NOTIF] Starting CME events refresh at {datetime.now(timezone.utc)}")
    db = SessionLocal()
    updated = 0
    deactivated = 0
    try:
        from app.models.cme_event import CMEEvent
        from datetime import date as date_type

        today = date_type.today()
        events = db.query(CMEEvent).filter(CMEEvent.is_active == True).all()

        for event in events:
            # Deactivate events that ended more than 7 days ago
            if event.end_date and event.end_date < today - timedelta(days=7):
                event.is_active = False
                event.status = "past"
                deactivated += 1
            elif event.start_date and event.start_date <= today and event.status == "upcoming":
                # Mark as "open" once started (registration still valid)
                event.status = "open"
                updated += 1
            elif (
                event.registration_deadline
                and event.registration_deadline < today
                and event.status == "upcoming"
            ):
                # Registration closed but event hasn't started
                event.status = "open"
                updated += 1

        db.commit()
        logger.info(
            f"[CRON-NOTIF] CME refresh complete: {updated} status updates, {deactivated} deactivated"
        )
    except Exception as e:
        logger.error(f"[CRON-NOTIF] cme_events_refresh_job failed: {e}")
        db.rollback()
    finally:
        db.close()


# ═══════════════════════════════════════════════════════════════════════
# TRILINGUAL HELPER
# ═══════════════════════════════════════════════════════════════════════

_FALLBACK_TITLES = {
    "midday": {
        "uz": "Tushlik vaqti sog'liq maslahati",
        "ru": "Совет дня (обед)",
        "en": "Your Midday Health Tip",
    },
    "evening": {
        "uz": "Kechki sog'liq maslahati",
        "ru": "Вечерний совет по здоровью",
        "en": "Your Evening Health Tip",
    },
}
_FALLBACK_BODIES = {
    "uz": "Kunlik sog'liq maslahatini o'qish uchun ilovani oching.",
    "ru": "Откройте приложение, чтобы прочитать совет дня.",
    "en": "Open the app to read your health tip.",
}


def _get_lang_card_content(card, lang: str, slot: str = "midday") -> tuple[str, str]:
    """Return (title, body) in patient's preferred language with EN fallback."""
    if lang == "ru":
        title = card.title_ru or card.title_en or _FALLBACK_TITLES[slot]["ru"]
        body = (card.content_ru or card.content_en or "")[:200]
    elif lang == "uz":
        title = card.title_uz or card.title_en or _FALLBACK_TITLES[slot]["uz"]
        body = (card.content_uz or card.content_en or "")[:200]
    else:
        title = card.title_en or _FALLBACK_TITLES[slot]["en"]
        body = (card.content_en or "")[:200]
    return title, body or _FALLBACK_BODIES.get(lang, _FALLBACK_BODIES["en"])


# ═══════════════════════════════════════════════════════════════════════
# JOB 12: PATIENT EDUCATION MIDDAY DELIVERY (1 PM)
# Delivers unread midday slot education cards to patients with active plans
# ═══════════════════════════════════════════════════════════════════════
async def patient_education_midday_delivery_job():
    """Send midday education card notifications to patients with active plans."""
    logger.info(
        f"[CRON-NOTIF] Starting patient education midday delivery at {datetime.now(timezone.utc)}"
    )
    db = SessionLocal()
    sent = 0
    try:
        active_plans = await db_in_thread_released(db, lambda: _active_current_plans(db))
        cutoff = datetime.now(timezone.utc) - timedelta(hours=6)

        for plan in active_plans:
            try:
                due = await db_in_thread_released(
                    db, lambda: _unread_card_for(db, plan, "midday", cutoff)
                )
                if due is None:
                    continue
                patient, card = due

                # normalize_language(): a patient may now be stored as "uz-cyrl"
                # (a plan-content script, not a separate content locale). The
                # evidence-base / message tables are keyed by BASE locale only, so
                # the raw code would match no row and the patient would silently
                # receive nothing.
                lang = normalize_language(getattr(patient, "primary_language", None))
                title, body = _get_lang_card_content(card, lang, slot="midday")
                await notify_async(
                    db,
                    "education_micro",
                    patient_id=patient.id,
                    title=title,
                    body=body,
                    reference_type="patient_education_card",
                    reference_id=card.id,
                )
                sent += 1

            except Exception as e:
                logger.error(
                    f"[CRON-NOTIF] Midday education delivery failed for patient {plan.patient_id}: {e}"
                )

        logger.info(f"[CRON-NOTIF] Patient education midday delivery: {sent} sent")
    except Exception as e:
        logger.error(f"[CRON-NOTIF] patient_education_midday_delivery_job failed: {e}")
    finally:
        await db_in_thread(db.close)


def _active_current_plans(db):
    from app.models.rehab_plan import RehabPlan

    return (
        db.query(RehabPlan)
        .filter(
            RehabPlan.status.in_(["active", "approved"]),
            RehabPlan.is_current_version == True,
        )
        .all()
    )


def _unread_card_for(db, plan, slot: str, cutoff):
    """`(patient, card)`: the plan's patient's oldest unread card for `slot`,
    unless an education push reached them since `cutoff`; else None. The
    delivery jobs call this in the threadpool: the scheduler runs them on the
    event loop."""
    from app.models.notification import Notification
    from app.models.patient import Patient
    from app.models.patient_education_card import PatientEducationCard

    patient = db.query(Patient).filter(Patient.id == plan.patient_id).first()
    if not patient or not patient.user_id:
        return None

    recent = (
        db.query(Notification)
        .filter(
            Notification.user_id == patient.user_id,
            Notification.notification_type == "education_micro",
            Notification.created_at >= cutoff,
        )
        .first()
    )
    if recent:
        return None

    card = (
        db.query(PatientEducationCard)
        .filter(
            PatientEducationCard.patient_id == patient.id,
            PatientEducationCard.slot_label == slot,
            PatientEducationCard.is_read == False,
            PatientEducationCard.firewall_status != "REJECTED",
        )
        .order_by(PatientEducationCard.delivered_at.asc())
        .first()
    )
    from app.services.patient_education_authority import card_is_authorized
    return (patient, card) if card and card_is_authorized(db, card) else None


# ═══════════════════════════════════════════════════════════════════════
# JOB 13: PATIENT EDUCATION EVENING DELIVERY (7 PM)
# Delivers unread evening slot education cards to patients with active plans
# ═══════════════════════════════════════════════════════════════════════
async def patient_education_evening_delivery_job():
    """Send evening education card notifications to patients with active plans."""
    logger.info(
        f"[CRON-NOTIF] Starting patient education evening delivery at {datetime.now(timezone.utc)}"
    )
    db = SessionLocal()
    sent = 0
    try:
        active_plans = await db_in_thread_released(db, lambda: _active_current_plans(db))
        cutoff = datetime.now(timezone.utc) - timedelta(hours=6)

        for plan in active_plans:
            try:
                due = await db_in_thread_released(
                    db, lambda: _unread_card_for(db, plan, "evening", cutoff)
                )
                if due is None:
                    continue
                patient, card = due

                # normalize_language(): a patient may now be stored as "uz-cyrl"
                # (a plan-content script, not a separate content locale). The
                # evidence-base / message tables are keyed by BASE locale only, so
                # the raw code would match no row and the patient would silently
                # receive nothing.
                lang = normalize_language(getattr(patient, "primary_language", None))
                title, body = _get_lang_card_content(card, lang, slot="evening")
                await notify_async(
                    db,
                    "education_micro",
                    patient_id=patient.id,
                    title=title,
                    body=body,
                    reference_type="patient_education_card",
                    reference_id=card.id,
                )
                sent += 1

            except Exception as e:
                logger.error(
                    f"[CRON-NOTIF] Evening education delivery failed for patient {plan.patient_id}: {e}"
                )

        logger.info(f"[CRON-NOTIF] Patient education evening delivery: {sent} sent")
    except Exception as e:
        logger.error(f"[CRON-NOTIF] patient_education_evening_delivery_job failed: {e}")
    finally:
        await db_in_thread(db.close)


# ═══════════════════════════════════════════════════════════════════════
# JOB 15: CLINICAL CASE GENERATION (Weekly, Sunday)
# Generates weekly clinical cases for doctor education news page (Tab 3)
# ═══════════════════════════════════════════════════════════════════════
async def clinical_case_generation_job():
    """Generate weekly clinical cases for all specialties."""
    logger.info(f"[CRON-NOTIF] Starting clinical case generation at {datetime.now(timezone.utc)}")
    db = SessionLocal()
    generated_total = 0
    errors = 0
    try:
        from app.services.clinical_case_generation_service import ClinicalCaseGenerationService

        service = ClinicalCaseGenerationService()

        specialties = [
            "neurology",
            "cardiology",
            "orthopedics",
            "pulmonology",
            "general",
            "pain_medicine",
        ]

        for specialty in specialties:
            try:
                cases = await service.generate_weekly_cases(db, specialty)
                generated_total += len(cases)
            except Exception as e:
                logger.error(
                    f"[CRON-NOTIF] Clinical case generation failed for specialty '{specialty}': {e}"
                )
                errors += 1

        logger.info(
            f"[CRON-NOTIF] Clinical case generation complete: "
            f"{generated_total} new cases, {errors} errors."
        )
    except Exception as e:
        logger.error(f"[CRON-NOTIF] clinical_case_generation_job failed: {e}")
    finally:
        db.close()


# ═══════════════════════════════════════════════════════════════════════
# TIER 2 COALESCE DISPATCHER (every 5 min)
# Flushes notification_coalesce_queue per doctor: groups events from the
# last 15 min into one push + in-app summary card.
# ═══════════════════════════════════════════════════════════════════════
COALESCE_WINDOW_MIN = 15
COALESCE_BATCH_THRESHOLD = 3


async def tier2_coalesce_dispatcher_job() -> None:
    """Flush coalesced tier 2 events for doctors with mature buffers."""
    logger.info(f"[CRON-NOTIF] tier2 coalesce dispatcher at {datetime.now(timezone.utc)}")
    from app.models.notification import NotificationCoalesceQueue, NotificationPreference
    from app.services.notification_service import NotificationService

    # The scheduler runs this every five minutes on the application's event
    # loop: each database step runs in the threadpool, and send_notification
    # commits before its provider call, so no transaction spans a send.
    db = SessionLocal()
    flushed_doctors = 0
    try:
        now = datetime.now(timezone.utc)

        # Group pending rows per user
        rows = await db_in_thread_released(
            db,
            lambda: (
                db.query(NotificationCoalesceQueue)
                .filter(NotificationCoalesceQueue.delivered_at.is_(None))
                .order_by(NotificationCoalesceQueue.user_id, NotificationCoalesceQueue.created_at)
                .all()
            ),
        )

        by_user: dict[int, list[NotificationCoalesceQueue]] = {}
        for row in rows:
            by_user.setdefault(row.user_id, []).append(row)

        ns = NotificationService(db)

        for user_id, batch in by_user.items():
            try:
                oldest_age_min = (
                    now
                    - batch[0].created_at.replace(tzinfo=batch[0].created_at.tzinfo or timezone.utc)
                ).total_seconds() / 60
                should_flush = (
                    len(batch) >= COALESCE_BATCH_THRESHOLD or oldest_age_min >= COALESCE_WINDOW_MIN
                )
                if not should_flush:
                    continue

                prefs = await db_in_thread_released(
                    db,
                    lambda: (
                        db.query(NotificationPreference)
                        .filter(NotificationPreference.user_id == user_id)
                        .first()
                    ),
                )
                if prefs and not prefs.tier2_enabled:
                    for row in batch:
                        row.delivered_at = now
                    continue

                # Keep the legacy summary text as a fallback (en/literal); the
                # template handles trilingual rendering at endpoint read time.
                title, body, by_event = _build_coalesce_summary(batch)
                await ns.send_notification(
                    user_id=user_id,
                    title=title,
                    body=body,
                    notification_type="tier2_digest",
                    priority="high",
                    template_key="tier2_digest_summary",
                    template_params={"count": len(batch), "events": by_event},
                )
                for row in batch:
                    row.delivered_at = now
                flushed_doctors += 1
            except Exception as exc:
                logger.error(f"[CRON-NOTIF] coalesce flush failed for user {user_id}: {exc}")

        await db_in_thread(db.commit)
        logger.info(f"[CRON-NOTIF] tier2 coalesce: {flushed_doctors} doctors flushed")
    except Exception as exc:
        await db_in_thread(db.rollback)
        logger.error(f"[CRON-NOTIF] tier2_coalesce_dispatcher_job failed: {exc}")
    finally:
        await db_in_thread(db.close)


def _build_coalesce_summary(batch) -> tuple[str, str, dict[str, int]]:
    """Compose summary push for N tier-2 events. Returns (title, body, by_event)."""
    count = len(batch)
    by_event: dict[str, int] = {}
    for row in batch:
        by_event[row.event_type] = by_event.get(row.event_type, 0) + 1
    title = f"{count} ta yangi harakat" if count > 1 else batch[0].title
    parts = []
    for event_type, n in by_event.items():
        label = _humanize_event_type(event_type)
        parts.append(f"{n} {label}" if n > 1 else label)
    body = " · ".join(parts) if count > 1 else batch[0].body
    return title, body, by_event


def _humanize_event_type(event_type: str) -> str:
    mapping = {
        "plan_pending_approval": "reja tasdiq",
        "teleconsult_invitation": "yangi booking",
        "teleconsult_patient_cancelled": "bekor qilingan qabul",
        "doctor_message": "xabar",
        "adverse_event": "salbiy holat",
        "adherence_critical": "adherence ogohlantirish",
    }
    return mapping.get(event_type, event_type.replace("_", " "))


# ═══════════════════════════════════════════════════════════════════════
# TIER 3+4 DIGEST DISPATCHERS (09:00 + 18:00 doctor-local)
# Flushes notification_digest_queue. Builds one push + in-app summary per
# doctor; per-doctor digest slot times honored.
# ═══════════════════════════════════════════════════════════════════════
async def doctor_digest_morning_dispatcher_job() -> None:
    await _doctor_digest_dispatch(slot="morning")


async def doctor_digest_midday_dispatcher_job() -> None:
    await _doctor_digest_dispatch(slot="midday")


async def doctor_digest_evening_dispatcher_job() -> None:
    await _doctor_digest_dispatch(slot="evening")


async def _doctor_digest_dispatch(slot: str) -> None:
    """Build digest push from tier 3+4 queue + content tables (EBContent etc)."""
    logger.info(f"[CRON-NOTIF] digest dispatcher slot={slot} at {datetime.now(timezone.utc)}")
    from app.models.doctor import Doctor
    from app.models.notification import NotificationDigestQueue, NotificationPreference
    from app.services.notification_service import NotificationService

    db = SessionLocal()
    delivered = 0
    try:
        now = datetime.now(timezone.utc)
        # v1096 (§7): local time is resolved PER DOCTOR inside the loop below.
        # It used to be computed once from a hardcoded Asia/Tashkent, which
        # made every doctor's configured slot time mean "Tashkent o'clock" —
        # so a doctor in another zone got their morning digest at the wrong
        # hour, or (with the ±30 min gate) not at all.
        from app.services.time_policy import user_zone

        def digest_for(doctor):
            """This doctor's `(rows, visible rows, language)` for this slot, or
            None. Runs in the threadpool: the scheduler awaits this job on the
            application's event loop, and `doctor.user` is a lazy load."""
            prefs = (
                db.query(NotificationPreference)
                .filter(NotificationPreference.user_id == doctor.user_id)
                .first()
            )
            if prefs and not (prefs.tier3_enabled or prefs.tier4_enabled):
                return None

            now_local = now.astimezone(user_zone(db, doctor.user_id)).time()

            # Respect per-doctor slot time (allow ±5 min jitter from cron)
            if prefs:
                # A missing attribute (pre-v1055 row read through an
                # older model) must not make midday deliver to everyone.
                target_time = {
                    "morning": getattr(prefs, "digest_morning_time", None),
                    "midday": getattr(prefs, "digest_midday_time", None),
                    "evening": getattr(prefs, "digest_evening_time", None),
                }.get(slot)
                if target_time:
                    delta_min = abs(
                        (now_local.hour * 60 + now_local.minute)
                        - (target_time.hour * 60 + target_time.minute)
                    )
                    if delta_min > 30:
                        return None  # not this doctor's slot

            rows = (
                db.query(NotificationDigestQueue)
                .filter(
                    NotificationDigestQueue.user_id == doctor.user_id,
                    NotificationDigestQueue.delivered_at.is_(None),
                )
                .order_by(NotificationDigestQueue.tier, NotificationDigestQueue.created_at)
                .all()
            )
            if not rows:
                return None

            # Filter by tier toggle + mute (router already filtered on enqueue,
            # but late prefs change may invalidate).
            visible = [r for r in rows if _digest_row_visible(r, prefs)]
            if not visible:
                for r in rows:
                    r.delivered_at = now
                return None

            return rows, visible, getattr(getattr(doctor, "user", None), "preferred_language", None)

        ns = NotificationService(db)
        doctors = await db_in_thread_released(db, lambda: db.query(Doctor).all())

        for doctor in doctors:
            try:
                if not doctor.user_id:
                    continue
                digest = await db_in_thread_released(db, partial(digest_for, doctor))
                if digest is None:
                    continue
                rows, visible, doctor_lang = digest
                title, body = _build_digest_summary(visible, slot, doctor_lang)
                digest_template = f"digest_{slot}_summary"
                await ns.send_notification(
                    user_id=doctor.user_id,
                    title=title,
                    body=body,
                    notification_type=f"digest_{slot}",
                    priority="normal",
                    template_key=digest_template,
                    template_params={"count": len(visible)},
                )
                for r in rows:
                    r.delivered_at = now
                delivered += 1
            except Exception as exc:
                logger.error(f"[CRON-NOTIF] digest flush failed for doctor {doctor.id}: {exc}")

        await db_in_thread(db.commit)
        logger.info(f"[CRON-NOTIF] digest {slot}: {delivered} doctors notified")
    except Exception as exc:
        await db_in_thread(db.rollback)
        logger.error(f"[CRON-NOTIF] _doctor_digest_dispatch slot={slot} failed: {exc}")
    finally:
        await db_in_thread(db.close)


def _digest_row_visible(row, prefs) -> bool:
    if not prefs:
        return True
    if row.tier == 3 and not prefs.tier3_enabled:
        return False
    if row.tier == 4 and not prefs.tier4_enabled:
        return False
    cat_mute = {
        "news": getattr(prefs, "mute_news", False),
        "clinical_cases": getattr(prefs, "mute_clinical_cases", False),
        "eb_digest": getattr(prefs, "mute_eb_digest", False),
        "documentation": getattr(prefs, "mute_documentation", False),
        "expiration": getattr(prefs, "mute_expiration", False),
    }
    if row.category and cat_mute.get(row.category):
        return False
    return True


# Digest wording per language. This used to be hardcoded Uzbek — "Ertalabki
# digest", "N ta eslatma" — and was sent to EVERY doctor, so a Russian- or
# English-reading doctor received an Uzbek push notification several times a
# day while the app itself was correctly translated around it.
#
# `users.preferred_language` already exists for exactly this ("Chrome +
# notification language ... so push notifications match in-app language"); the
# digest simply never read it.
_DIGEST_STRINGS = {
    "en": {
        "morning": "Morning digest",
        "midday": "Midday digest",
        "evening": "Evening digest",
        "reminders": "{n} reminders",
        "materials": "{n} new materials",
    },
    "ru": {
        "morning": "Утренняя сводка",
        "midday": "Дневная сводка",
        "evening": "Вечерняя сводка",
        "reminders": "напоминаний: {n}",
        "materials": "новых материалов: {n}",
    },
    "uz": {
        "morning": "Ertalabki digest",
        "midday": "Kunduzgi digest",
        "evening": "Kechqurungi digest",
        "reminders": "{n} ta eslatma",
        "materials": "{n} ta yangi material",
    },
}

# Uzbek stays the default: it is what every doctor received before this change,
# so an unset preference cannot silently switch anyone's notifications.
_DIGEST_DEFAULT_LANG = "uz"


def _digest_lang(raw: str | None) -> str:
    """Normalise a stored preference to a supported digest language.

    Accepts the region-tagged and script-tagged forms the frontend stores
    (`ru-RU`, `uz-Cyrl`, `en_GB`), because a doctor whose locale is `ru-RU`
    must not silently fall back to Uzbek.
    """
    code = (raw or "").strip().lower().replace("_", "-")
    if not code:
        return _DIGEST_DEFAULT_LANG
    base = code.split("-", 1)[0]
    return base if base in _DIGEST_STRINGS else _DIGEST_DEFAULT_LANG


def _build_digest_summary(rows, slot: str, lang: str | None = None) -> tuple[str, str]:
    strings = _DIGEST_STRINGS[_digest_lang(lang)]
    tier3 = [r for r in rows if r.tier == 3]
    tier4 = [r for r in rows if r.tier == 4]
    parts = []
    if tier3:
        parts.append(strings["reminders"].format(n=len(tier3)))
    if tier4:
        parts.append(strings["materials"].format(n=len(tier4)))
    title = strings.get(slot, strings["morning"])
    body = " · ".join(parts) if parts else ""
    # Append first 2 items as preview
    if rows:
        preview = "\n".join([f"• {r.title[:64]}" for r in rows[:2]])
        body = f"{body}\n{preview}".strip()
    return title, body


# ═══════════════════════════════════════════════════════════════════════
# ADHERENCE CRITICAL DETECTOR (daily 18:00)
# Detects patients with 3+ consecutive missed sessions; fires tier 2 push
# to assigned doctor.
# ═══════════════════════════════════════════════════════════════════════
async def adherence_critical_detector_job() -> None:
    logger.info(f"[CRON-NOTIF] adherence_critical_detector at {datetime.now(timezone.utc)}")
    from app.models.patient import Patient
    from app.models.doctor_patient import DoctorPatient, active_assignment_filter
    from app.models.daily_task import DailyTask

    db = SessionLocal()
    fired = 0
    # Look back over the recent window of scheduled days. Tasks are flipped to
    # 'missed' by the missed-task sweeper once their day has passed.
    cutoff_date = clinic_today() - timedelta(days=7)

    def critical_label(rel):
        """The patient's display name when 3+ of the recent tasks were missed,
        else None. Runs in the threadpool: the scheduler runs this job on the
        event loop."""
        missed = (
            db.query(DailyTask)
            .filter(
                DailyTask.patient_id == rel.patient_id,
                DailyTask.scheduled_date >= cutoff_date,
                DailyTask.status == "missed",
            )
            .order_by(DailyTask.scheduled_date.desc())
            .limit(5)
            .all()
        )
        if len(missed) < 3:
            return None

        patient = db.query(Patient).filter(Patient.id == rel.patient_id).first()
        patient_label = f"Patient #{rel.patient_id}"
        if patient and patient.user_id:
            from app.models.user import User

            u = db.query(User).filter(User.id == patient.user_id).first()
            if u and getattr(u, "full_name", None):
                patient_label = u.full_name
        return patient_label

    try:
        # Find assigned patients with recent missed daily tasks.
        relations = await db_in_thread_released(
            db, lambda: db.query(DoctorPatient).filter(active_assignment_filter()).all()
        )
        for rel in relations:
            try:
                patient_label = await db_in_thread_released(db, partial(critical_label, rel))
                if patient_label is None:
                    continue

                await notify_async(
                    db,
                    "adherence_summary",
                    doctor_user_id=rel.doctor_id,
                    patient_id=rel.patient_id,
                    template_key="adherence_summary",
                    template_params={
                        "patient_id": rel.patient_id,
                        "patient_name": patient_label,
                        "missed_count": 3,
                        "window_days": 7,
                    },
                    severity="high",
                    reference_type="patient",
                    reference_id=rel.patient_id,
                    dedup_ref_key=f"patient:{rel.patient_id}",
                )
                fired += 1
            except Exception as exc:
                logger.error(
                    f"[CRON-NOTIF] adherence_critical flush failed for rel {rel.id}: {exc}"
                )

        logger.info(f"[CRON-NOTIF] adherence_critical: {fired} alerts fired")
    except Exception as exc:
        logger.error(f"[CRON-NOTIF] adherence_critical_detector_job failed: {exc}")
    finally:
        await db_in_thread(db.close)


# ═══════════════════════════════════════════════════════════════════════
# MDT MEETING STARTING REMINDER (every 5 min)
# Scans MdtMeeting rows whose meeting_date falls in the next 5–15 min and
# fires tier 1 mdt_meeting_starting push to every member. Dedup window
# (set on the routing rule) prevents repeat pushes inside 30 min.
# ═══════════════════════════════════════════════════════════════════════
# Each lead variant has its own scan window — ±2.5 min around the target
# minute mark so a 5-min cron tick catches the meeting exactly once.
_MDT_REMINDER_WINDOW_MIN = 2.5
_LEAD_LABEL_TOKEN = {10: "10min", 60: "60min", 1440: "24h"}

# The MDT reminder contract, in one place.
#
# Maps each expected lead time to the scheduler job id that implements it. The
# doctor dashboard reads this to report readiness, so "what the product promises"
# and "what the scheduler runs" cannot drift apart silently — which they had:
# the dashboard hard-coded a note claiming all three needed wiring while two were
# already running, and naming a 24-hour reminder that did not exist.
MDT_REMINDER_JOBS: dict[int, str] = {
    1440: "mdt_meeting_24h_reminder",
    60: "mdt_meeting_60min_reminder",
    10: "mdt_meeting_starting_dispatcher",
}


async def _mdt_meeting_reminder_for_lead(lead_minutes: int) -> None:
    """Shared cron impl — fires `mdt_meeting_starting` at `lead_minutes`
    before the scheduled meeting_date. Dedup_ref_key embeds the lead so the
    10-min and 1-hour reminders never collide.
    """
    logger.info(
        f"[CRON-NOTIF] mdt_meeting_starting lead={lead_minutes}m at {datetime.now(timezone.utc)}"
    )
    from app.models.mdt import MdtMeeting, MdtMember
    from app.services.notification_router import notify_async

    # Every five minutes, three times over, on the application's event loop:
    # the reads run in the threadpool, and notify_async stages and commits
    # there before it pushes.
    db = SessionLocal()
    fired = 0
    try:
        now = datetime.now(timezone.utc)
        target = now + timedelta(minutes=lead_minutes)
        window_start = target - timedelta(minutes=_MDT_REMINDER_WINDOW_MIN)
        window_end = target + timedelta(minutes=_MDT_REMINDER_WINDOW_MIN)

        meetings = await db_in_thread_released(
            db,
            lambda: (
                db.query(MdtMeeting)
                .filter(
                    MdtMeeting.meeting_date >= window_start,
                    MdtMeeting.meeting_date <= window_end,
                )
                .all()
            ),
        )
        lead_token = _LEAD_LABEL_TOKEN.get(lead_minutes, f"{lead_minutes}min")
        for meeting in meetings:
            try:
                members = await db_in_thread_released(
                    db,
                    lambda: (
                        db.query(MdtMember)
                        .filter(
                            MdtMember.team_id == meeting.team_id,
                            MdtMember.is_active == True,  # noqa: E712
                            MdtMember.user_id.isnot(None),
                        )
                        .all()
                    ),
                )
                iso = meeting.meeting_date.isoformat()
                for m in members:
                    await notify_async(
                        db,
                        "mdt_meeting_starting",
                        doctor_user_id=m.user_id,
                        template_key="mdt_meeting_starting_reminder",
                        template_params={
                            "start_time": iso,
                            "lead_label": lead_token,
                        },
                        severity="critical",
                        reference_type="mdt_meeting",
                        reference_id=meeting.id,
                        dedup_ref_key=f"meeting:{meeting.id}:start:{lead_token}",
                    )
                    fired += 1
            except Exception as exc:
                logger.error(
                    f"[CRON-NOTIF] mdt_meeting_starting failed for meeting {meeting.id}: {exc}"
                )
        logger.info(
            f"[CRON-NOTIF] mdt_meeting_starting lead={lead_minutes}m: {fired} notifications fired"
        )
    except Exception as exc:
        logger.error(f"[CRON-NOTIF] mdt_meeting_reminder_for_lead({lead_minutes}m) failed: {exc}")
    finally:
        await db_in_thread(db.close)


async def mdt_meeting_starting_dispatcher_job() -> None:
    """10-min lead reminder (legacy name kept for scheduler compat)."""
    await _mdt_meeting_reminder_for_lead(10)


async def mdt_meeting_60min_reminder_job() -> None:
    """1-hour lead reminder (new variant — same template, different lead)."""
    await _mdt_meeting_reminder_for_lead(60)


async def mdt_meeting_24h_reminder_job() -> None:
    """24-hour lead reminder.

    The product has named a 24h reminder for as long as the dashboard note has
    existed; only the job was missing. Nothing new is invented here — the shared
    helper is parameterised by lead minutes and embeds the lead in the dedup key,
    so this is the same path as the 10-minute and 1-hour reminders with a
    different number.
    """
    await _mdt_meeting_reminder_for_lead(1440)


# ═══════════════════════════════════════════════════════════════════════
# TELECONSULT 10-MIN REMINDER
# Runs every 5 min. Fires push to patient + tier-1 push to doctor for
# every "scheduled" session starting in ~10 min. Dedup_minutes=30 on
# the routing rule prevents re-firing if the scheduler cycle overlaps.
# ═══════════════════════════════════════════════════════════════════════
_TELECONSULT_REMINDER_WINDOW_MIN = 2.5  # ±window around the lead-time mark


async def _teleconsult_reminder_for_lead(lead_minutes: int) -> None:
    """Shared cron impl — fires patient + doctor reminder at `lead_minutes`
    before scheduled_at. Dedup_ref_key carries the lead token so 10-min
    and 1-hour cron variants stay independent.
    """
    logger.info(
        f"[CRON-NOTIF] teleconsult_reminder lead={lead_minutes}m at {datetime.now(timezone.utc)}"
    )
    from app.models.teleconsultation import TeleconsultSession
    from app.models.patient import Patient
    from app.models.user import User
    from app.services.notification_router import notify_async

    # Every five minutes, twice over, on the application's event loop: the
    # reads run in the threadpool (Patient.full_name lazy-loads its User), and
    # notify_async stages and commits there before it pushes.
    db = SessionLocal()
    fired = 0

    def parties(session):
        """`(patient user id, doctor name, patient name)`, or None."""
        patient = db.query(Patient).filter(Patient.id == session.patient_id).first()
        doctor = db.query(User).filter(User.id == session.doctor_id).first()
        if not patient or not doctor:
            return None
        return (
            patient.user_id,
            doctor.full_name or f"Dr. #{doctor.id}",
            patient.full_name or f"Patient #{patient.id}",
        )

    try:
        now = datetime.now(timezone.utc)
        target = now + timedelta(minutes=lead_minutes)
        window_start = target - timedelta(minutes=_TELECONSULT_REMINDER_WINDOW_MIN)
        window_end = target + timedelta(minutes=_TELECONSULT_REMINDER_WINDOW_MIN)

        sessions = await db_in_thread_released(
            db,
            lambda: (
                db.query(TeleconsultSession)
                .filter(
                    TeleconsultSession.scheduled_at >= window_start,
                    TeleconsultSession.scheduled_at <= window_end,
                    TeleconsultSession.status == "scheduled",
                )
                .all()
            ),
        )
        lead_token = _LEAD_LABEL_TOKEN.get(lead_minutes, f"{lead_minutes}min")
        for session in sessions:
            try:
                found = await db_in_thread_released(db, lambda: parties(session))
                if found is None:
                    continue
                patient_user_id, doctor_name, patient_name = found

                appt_time = session.scheduled_at.strftime("%H:%M")

                if patient_user_id:
                    await notify_async(
                        db,
                        "teleconsult_reminder_patient",
                        patient_id=session.patient_id,
                        template_key="teleconsult_reminder_patient",
                        template_params={
                            "doctor_name": doctor_name,
                            "appointment_time": appt_time,
                            "lead_label": lead_token,
                        },
                        severity="high",
                        reference_type="teleconsult_session",
                        reference_id=session.id,
                        dedup_ref_key=f"session:{session.id}:{lead_token}_patient",
                    )
                    fired += 1

                await notify_async(
                    db,
                    "teleconsult_reminder_doctor",
                    doctor_user_id=session.doctor_id,
                    template_key="teleconsult_reminder_doctor",
                    template_params={
                        "patient_name": patient_name,
                        "appointment_time": appt_time,
                        "session_code": session.session_code,
                        "lead_label": lead_token,
                    },
                    severity="high",
                    reference_type="teleconsult_session",
                    reference_id=session.id,
                    dedup_ref_key=f"session:{session.id}:{lead_token}_doctor",
                )
                fired += 1
            except Exception as exc:
                logger.error(
                    f"[CRON-NOTIF] teleconsult_reminder failed for session {session.id}: {exc}"
                )
        logger.info(
            f"[CRON-NOTIF] teleconsult_reminder lead={lead_minutes}m: {fired} notifications fired"
        )
    except Exception as exc:
        logger.error(f"[CRON-NOTIF] teleconsult_reminder_for_lead({lead_minutes}m) failed: {exc}")
    finally:
        await db_in_thread(db.close)


async def teleconsult_reminder_job() -> None:
    """10-min lead reminder (legacy name kept for scheduler compat)."""
    await _teleconsult_reminder_for_lead(10)


async def teleconsult_60min_reminder_job() -> None:
    """1-hour lead reminder — fires for both patient + doctor."""
    await _teleconsult_reminder_for_lead(60)


# ═══════════════════════════════════════════════════════════════════════
# JOB: PUSH DELIVERY RETRY SWEEPER (v1096, spec §9 / §22.16)
# Gives `delivery_state='retrying'` its meaning. Without this the state was
# only ever a label — a transient FCM/APNS fault meant the notification was
# lost even though the clinical event survived.
# ═══════════════════════════════════════════════════════════════════════


# A retry is attempted no sooner than this after the previous one, so a
# provider having a bad minute is not hammered by the whole backlog at once.
_RETRY_BACKOFF_MINUTES = 5
# Rows older than this are abandoned: a "your exercise is due" push delivered
# hours late is worse than not delivered, and a stale critical row is the
# escalation sweeper's problem, not the retry sweeper's.
_RETRY_MAX_AGE_HOURS = 6
_RETRY_BATCH = 200


async def push_retry_sweeper_job() -> None:
    """Recover committed first-attempt intents and bounded transient retries.

    Coalesced/digest inbox rows have no eligible_at and stay with their own
    dispatcher. Delivery claims each push in one short recipient-scoped
    transaction and records its outcome in a second; no lock or transaction is
    held across the send (notification_push_delivery).
    """
    from app.models.notification import Notification
    from app.services.notification_push_delivery import due_push_filter, deliver_prepared_pushes

    def scan(db):
        identities = (
            db.query(Notification.id, Notification.user_id)
            .filter(
                due_push_filter(datetime.now(timezone.utc)),
            )
            .order_by(Notification.created_at, Notification.id)
            .limit(_RETRY_BATCH)
            .all()
        )
        return identities, db.get_bind()

    # The scheduler runs this job on the application's event loop.
    try:
        identities, bind = await db_in_fresh_session(SessionLocal, scan)
    except Exception:
        logger.exception("[CRON-NOTIF] Push recovery scan failed")
        return
    result = await deliver_prepared_pushes(bind, identities)
    if identities:
        logger.info(
            "[CRON-NOTIF] Push recovery candidates=%s sent=%s errors=%s",
            len(identities),
            len(result["channels_succeeded"]),
            len(result["errors"]),
        )


# ═══════════════════════════════════════════════════════════════════════
# CRITICAL ESCALATION SWEEPER (every 5 min) — spec §18.9
# The audit's most clinically consequential finding: acknowledge and resolve
# endpoints existed, but NOTHING WATCHED FOR THEIR ABSENCE. A tier-1 red flag
# delivered to a doctor who had gone off shift stayed unacknowledged forever,
# and no query could even name the set of such rows.
#
# This job is the missing arm of the closed loop:
#
#   detected -> queued -> delivered -> acknowledged -> action -> resolved
#                                  └── (silence) ──> ESCALATED ──┘
#
# It never invents urgency. It only acts on rows the ROUTER armed at emission
# with a per-event deadline; an unarmed row is invisible here by construction.
# ═══════════════════════════════════════════════════════════════════════

_ESCALATION_BATCH = 100


async def critical_escalation_sweeper_job() -> None:
    """Re-route critical notifications nobody acknowledged in time."""
    from app.models.notification import Notification
    from app.models.patient import Patient
    from app.services.escalation_policy import (
        ESCALATION_EVENT,
        MAX_ESCALATION_AGE_HOURS,
        next_recipient,
    )

    # Every five minutes on the application's event loop: the reads and the
    # commit run in the threadpool, and notify_async stages and commits there
    # before it pushes.
    db = SessionLocal()
    escalated = exhausted = abandoned = 0

    def recipient_and_label(notif):
        """The next clinician, and the name the page shows (Patient.full_name
        lazy-loads its User)."""
        recipient = next_recipient(db, patient_id=notif.patient_id, current_user_id=notif.user_id)
        patient_label = f"Patient #{notif.patient_id}"
        if recipient and notif.patient_id:
            patient = db.query(Patient).filter(Patient.id == notif.patient_id).first()
            if patient and getattr(patient, "full_name", None):
                patient_label = patient.full_name
        return recipient, patient_label

    try:
        now = datetime.now(timezone.utc)
        too_old = now - timedelta(hours=MAX_ESCALATION_AGE_HOURS)

        rows = await db_in_thread_released(
            db,
            lambda: (
                db.query(Notification)
                .filter(
                    Notification.escalation_deadline_at.isnot(None),
                    Notification.escalation_deadline_at <= now,
                    # Idempotency: one escalation per row, so an overlapping run
                    # cannot page the second clinician twice about one alert.
                    Notification.escalated_at.is_(None),
                    # The two ways the loop closes legitimately. Both are checked
                    # because a doctor may resolve an event without ever tapping
                    # acknowledge — the clinical work is what matters, not the tap.
                    Notification.acknowledged_at.is_(None),
                    Notification.is_resolved.is_(False),
                )
                .order_by(Notification.escalation_deadline_at.asc())
                .limit(_ESCALATION_BATCH)
                .all()
            ),
        )

        for notif in rows:
            try:
                deadline = notif.escalation_deadline_at
                if deadline is not None and deadline.tzinfo is None:
                    deadline = deadline.replace(tzinfo=timezone.utc)

                # Past the outer horizon the clinical situation has almost
                # certainly been handled off-platform. Paging someone about it
                # now would be noise about stale information — so the row is
                # closed out as expired rather than escalated, and stays
                # queryable as such.
                if deadline is not None and deadline < too_old:
                    notif.escalated_at = now
                    notif.escalation_level = -1
                    abandoned += 1
                    continue

                recipient, patient_label = await db_in_thread_released(
                    db, partial(recipient_and_label, notif)
                )
                if not recipient:
                    # Nobody to escalate to is itself a finding — a patient
                    # with a single clinician and no clinic admin has no
                    # safety net. Recorded, not silently retried forever.
                    notif.escalated_at = now
                    notif.escalation_level = -1
                    exhausted += 1
                    logger.warning(
                        "[CRON-NOTIF] escalation exhausted for notification %s "
                        "(patient %s): no secondary recipient",
                        notif.id,
                        notif.patient_id,
                    )
                    continue

                waited = int(max((now - deadline).total_seconds() // 60, 0)) if deadline else 0
                sent_at = notif.sent_at or notif.created_at
                if sent_at is not None:
                    if sent_at.tzinfo is None:
                        sent_at = sent_at.replace(tzinfo=timezone.utc)
                    waited = int(max((now - sent_at).total_seconds() // 60, 0))

                await notify_async(
                    db,
                    ESCALATION_EVENT,
                    doctor_user_id=recipient,
                    patient_id=notif.patient_id,
                    template_key=ESCALATION_EVENT,
                    template_params={
                        "patient_name": patient_label,
                        "waited_minutes": waited,
                        "original_type": notif.notification_type,
                    },
                    severity="critical",
                    # Points back at the ORIGINAL row, so the second clinician
                    # opens the alert that went unanswered rather than a fresh,
                    # contextless copy of it.
                    reference_type="notification",
                    reference_id=notif.id,
                    dedup_ref_key=f"escalation:{notif.id}",
                )

                notif.escalated_at = now
                notif.escalated_to_user_id = recipient
                notif.escalation_level = int(notif.escalation_level or 0) + 1
                escalated += 1
            except Exception as exc:
                logger.error(f"[CRON-NOTIF] escalation failed for notification {notif.id}: {exc}")

        await db_in_thread(db.commit)
        if escalated or exhausted or abandoned:
            logger.info(
                "[CRON-NOTIF] escalation_sweeper: %s escalated, %s exhausted, %s expired",
                escalated,
                exhausted,
                abandoned,
            )
    except Exception as exc:
        logger.error(f"[CRON-NOTIF] critical_escalation_sweeper_job failed: {exc}")
    finally:
        await db_in_thread(db.close)


# ═══════════════════════════════════════════════════════════════════════
# TOMORROW PREVIEW (hourly) — spec §6 / §18.5 "previous evening"
# `patient_upcoming.py` renders a "Tomorrow" LABEL on a pull endpoint; nothing
# pushed. Patients only learned tomorrow's load by opening the app, which is
# the opposite of the §21 pocket-companion principle.
#
# Runs hourly and fires only for patients whose LOCAL clock is inside the
# evening window, so a single UTC cron serves every timezone (§7). The dedup
# window on the routing rule makes a double tick a no-op.
# ═══════════════════════════════════════════════════════════════════════

# 20:00–21:00 local. Late enough that tomorrow's plan is settled, early
# enough to be actionable — and outside the default 22:00 quiet-hours start,
# so the preview never depends on a quiet-hours exemption it should not have.
_PREVIEW_LOCAL_HOUR = 20
_PREVIEW_BATCH = 500


async def patient_tomorrow_preview_job() -> None:
    """Evening push summarising tomorrow's approved plan."""
    from app.models.daily_task import DailyTask
    from app.models.patient import Patient
    from app.models.teleconsultation import TeleconsultSession
    from app.services.time_policy import user_zone

    # Hourly on the application's event loop: each patient's reads run in the
    # threadpool, and notify_async stages and commits there before it pushes.
    db = SessionLocal()
    sent = skipped_empty = 0

    def preview(patient, now):
        """`(tomorrow, task count, note)` inside the patient's evening window,
        else None. A count of 0 is an empty day."""
        local_now = now.astimezone(user_zone(db, patient.user_id))
        if local_now.hour != _PREVIEW_LOCAL_HOUR:
            return None

        tomorrow = local_now.date() + timedelta(days=1)
        tasks = (
            db.query(DailyTask)
            .filter(
                DailyTask.patient_id == patient.id,
                DailyTask.scheduled_date == tomorrow,
            )
            .all()
        )
        # §18.6/§8: an empty day earns no notification. "You have
        # nothing tomorrow" is the definition of a low-value push, and
        # sending it is how a companion becomes a nuisance.
        if not tasks:
            return tomorrow, 0, ""

        # §6 also asks the evening preview to cover appointments.
        # A rehab task carries only a `scheduled_date` — there is no
        # per-task clock time in the schema — so the only real time
        # tomorrow holds is an appointment, and that is what gets
        # reported. Inventing a task time from the patient's reminder
        # preference would read as a plan commitment the plan does
        # not actually make.
        day_start = datetime.combine(tomorrow, dt_time.min, tzinfo=local_now.tzinfo).astimezone(
            timezone.utc
        )
        day_end = day_start + timedelta(days=1)
        appointments = (
            db.query(TeleconsultSession)
            .filter(
                TeleconsultSession.patient_id == patient.id,
                TeleconsultSession.status == "scheduled",
                TeleconsultSession.scheduled_at >= day_start,
                TeleconsultSession.scheduled_at < day_end,
            )
            .order_by(TeleconsultSession.scheduled_at.asc())
            .all()
        )

        # One line of preparation context, only when there is one to
        # give. §6 asks for "preparation, unusual restrictions"; a
        # generic filler sentence would train the patient to skim.
        restrictions = [
            (t.precautions or "").strip() for t in tasks if (t.precautions or "").strip()
        ]
        if appointments:
            appt_local = appointments[0].scheduled_at.astimezone(local_now.tzinfo)
            note = f"Appointment at {appt_local.strftime('%H:%M')}."
        elif restrictions:
            note = restrictions[0][:120]
        else:
            note = ""
        return tomorrow, len(tasks), note

    try:
        now = datetime.now(timezone.utc)

        patients = await db_in_thread_released(
            db,
            lambda: (
                db.query(Patient).filter(Patient.user_id.isnot(None)).limit(_PREVIEW_BATCH).all()
            ),
        )

        for patient in patients:
            try:
                found = await db_in_thread_released(db, partial(preview, patient, now))
                if found is None:
                    continue
                tomorrow, task_count, note = found
                if not task_count:
                    skipped_empty += 1
                    continue

                await notify_async(
                    db,
                    "tomorrow_preview",
                    patient_id=patient.id,
                    template_key="tomorrow_preview",
                    template_params={
                        "task_count": task_count,
                        "note": note,
                    },
                    severity="normal",
                    reference_type="patient",
                    reference_id=patient.id,
                    dedup_ref_key=f"preview:{patient.id}:{tomorrow.isoformat()}",
                )
                sent += 1
            except Exception as exc:
                logger.error(
                    f"[CRON-NOTIF] tomorrow_preview failed for patient {patient.id}: {exc}"
                )

        await db_in_thread(db.commit)
        if sent or skipped_empty:
            logger.info(
                "[CRON-NOTIF] tomorrow_preview: %s sent, %s skipped (empty day)",
                sent,
                skipped_empty,
            )
    except Exception as exc:
        logger.error(f"[CRON-NOTIF] patient_tomorrow_preview_job failed: {exc}")
    finally:
        await db_in_thread(db.close)
