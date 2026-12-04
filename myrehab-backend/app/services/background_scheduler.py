"""
# NOTIF-SYSTEM-v1
Background Scheduler v3.0 - APScheduler integration for automatic task generation + evidence maintenance
Runs inside FastAPI application - no external cron needed!

MEDIUM-06 NOTE: For high-scale production, consider moving to:
- Celery + Redis for distributed task queue
- Separate worker process with APScheduler
- AWS Lambda / Cloud Functions for serverless scheduling
Current implementation is suitable for up to ~1000 daily active patients.
"""

from apscheduler.events import (
    EVENT_JOB_ERROR,
    EVENT_JOB_EXECUTED,
    EVENT_JOB_MAX_INSTANCES,
    EVENT_JOB_MISSED,
    EVENT_JOB_SUBMITTED,
)
from apscheduler.schedulers.asyncio import AsyncIOScheduler
import asyncio
import contextvars

from app.core.db_thread import (
    SCHEDULER_DB_EXECUTOR,
    db_in_thread,
    db_in_thread_released,
    hop_executor,
    off_the_loop,
)

# HIGH-05: Thread pool for blocking DB operations; the scheduler's own (P2-T18).
# Work goes in through contextvars.copy_context().run, as db_in_thread does, so
# a ContextVar (RLS scope) set there never outlives it in the reused thread.
_executor = SCHEDULER_DB_EXECUTOR
from apscheduler.triggers.cron import CronTrigger
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import logging
from sqlalchemy import text

from app.db.database import SessionLocal, dispose_scheduler_engine, scheduler_engine
from app.services.task_scheduler import TaskSchedulerService
from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError
from app.core.clinic_time import clinic_today

logger = logging.getLogger(__name__)

class MarkedScheduler(AsyncIOScheduler):
    """AsyncIOScheduler whose every job runs inside the scheduled-job marker (F-11).

    _real_add_job is where APScheduler stores every job, whether it was added before start
    (pending) or while running, so wrapping here marks every job, including one added later: a
    paid LLM request made under the marker is refused by llm_router while
    SCHEDULED_LLM_JOBS_ENABLED is false (app/core/scheduled_llm_gate.py), and the run is reported
    as skipped. Jobs that make no LLM call are unaffected.
    """

    def _real_add_job(self, job, jobstore_alias, replace_existing):
        from app.core.scheduled_llm_gate import mark_scheduled_job

        job._modify(func=mark_scheduled_job(job.func, job_id=job.id))
        return super()._real_add_job(job, jobstore_alias, replace_existing)


# Global scheduler instance
scheduler = MarkedScheduler()
_scheduler_lock_db = None
_SCHEDULER_LOCK_ID = 81810061

# Submit-time cache so the run ledger can record real execution duration:
# EVENT_JOB_SUBMITTED stamps the start, EVENT_JOB_EXECUTED/ERROR reads it.
# Keyed by (job_id, scheduled_run_time_iso); bounded — entries are popped on
# completion and the whole cache is tiny (one per in-flight run).
_job_submit_times: dict[tuple, datetime] = {}

# The events _on_job_event writes to the run ledger.
_LEDGER_EVENTS = EVENT_JOB_EXECUTED | EVENT_JOB_ERROR | EVENT_JOB_MISSED | EVENT_JOB_MAX_INSTANCES


def _record_job_run(status, job_id, job_name, scheduled_run_time, duration_ms, error):
    """Write one row to the scheduler_job_runs ledger. Best-effort and fully
    self-contained (own session) — observability must never perturb a job or the
    scheduler. Silently returns on any failure."""
    try:
        from app.models.scheduler_job_run import SchedulerJobRun

        db = SessionLocal()
        try:
            db.add(
                SchedulerJobRun(
                    job_id=str(job_id)[:120],
                    job_name=(job_name or None) and str(job_name)[:200],
                    status=status,
                    scheduled_run_time=scheduled_run_time,
                    duration_ms=duration_ms,
                    error=(str(error)[:4000] if error else None),
                )
            )
            db.commit()
        finally:
            db.close()
    except Exception:  # noqa: BLE001 — never let observability break a job
        pass


def _record_job_run_off_the_loop(*args):
    """APScheduler dispatches every job's completion, error and miss on the
    event loop: the ledger write (a pool checkout and a commit) goes to the
    scheduler's threads, in a copy of the caller's context, and the future is
    returned. Called with no loop running, as the ledger tests call the
    listener, it writes inline."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return _record_job_run(*args)
    return SCHEDULER_DB_EXECUTOR.submit(contextvars.copy_context().run, _record_job_run, *args)


def _on_job_event(event):
    """APScheduler listener: persist every job execution / error / miss to the
    run ledger so job liveness and failures are durably queryable instead of
    living only in ephemeral logs. Errors and misses are also logged at ERROR/
    WARNING so external log-based alerting can catch them."""
    job = scheduler.get_job(event.job_id) if scheduler.running else None
    job_name = job.name if job else None
    if event.code == EVENT_JOB_MAX_INSTANCES:
        # The previous run is still going, so this one never starts. On two
        # scheduler threads a long whole-job holder can cause it.
        sched_time = (event.scheduled_run_times or [None])[-1]
        logger.warning("[CRON-LEDGER] job SKIPPED job=%s scheduled=%s", event.job_id, sched_time)
        return _record_job_run_off_the_loop(
            "skipped", event.job_id, job_name, sched_time, None, None
        )
    sched_time = getattr(event, "scheduled_run_time", None)
    key = (event.job_id, sched_time.isoformat() if sched_time else None)
    submitted = _job_submit_times.pop(key, None)
    duration_ms = None
    if submitted is not None:
        duration_ms = max(0, int((datetime.now(timezone.utc) - submitted).total_seconds() * 1000))

    if event.code == EVENT_JOB_MISSED:
        logger.warning("[CRON-LEDGER] job MISSED job=%s scheduled=%s", event.job_id, sched_time)
        return _record_job_run_off_the_loop(
            "missed", event.job_id, job_name, sched_time, None, None
        )
    elif event.code == EVENT_JOB_ERROR:
        logger.error(
            "[CRON-LEDGER] job ERROR job=%s: %s", event.job_id, getattr(event, "exception", None)
        )
        return _record_job_run_off_the_loop(
            "error",
            event.job_id,
            job_name,
            sched_time,
            duration_ms,
            getattr(event, "exception", None),
        )
    else:  # EVENT_JOB_EXECUTED
        from app.core.scheduled_llm_gate import SKIPPED

        if getattr(event, "retval", None) is SKIPPED:
            # SCHEDULED_LLM_JOBS_ENABLED=false refused this run's paid LLM call (F-11).
            return _record_job_run_off_the_loop(
                "skipped", event.job_id, job_name, sched_time, duration_ms, None
            )
        return _record_job_run_off_the_loop(
            "executed", event.job_id, job_name, sched_time, duration_ms, None
        )


def _on_job_submitted(event):
    """Stamp the start time so _on_job_event can compute execution duration."""
    times = getattr(event, "scheduled_run_times", None) or []
    for t in times:
        _job_submit_times[(event.job_id, t.isoformat())] = datetime.now(timezone.utc)


@off_the_loop
def user_session_retention_job():
    """Prune ``user_sessions`` so it never grows unbounded.

    Measured on production: 28,328 rows, of which 24,581 were already past
    expires_at and 647 were live. Every sign-in and every workspace entry mints
    a row and nothing ever removed one, so the table grew monotonically and
    /auth/sessions scanned it.

    Retention is deliberately generous and keyed on the session already being
    finished: a row is removed only once it is expired-or-revoked AND that
    happened more than 30 days ago. A live session is never touched whatever its
    age, and a recently-revoked one is kept so "who was signed in when" remains
    answerable for a month after the fact — which is the reason to revoke in the
    first place.
    """
    db = SessionLocal()
    try:
        cutoff = datetime.now(timezone.utc) - timedelta(days=30)
        deleted = db.execute(
            text(
                """
                DELETE FROM user_sessions
                 WHERE (revoked_at IS NOT NULL AND revoked_at < :cutoff)
                    OR (expires_at IS NOT NULL AND expires_at < :cutoff)
                """
            ),
            {"cutoff": cutoff},
        ).rowcount
        db.commit()
        logger.info("[CRON] user_session_retention pruned %s finished sessions", deleted or 0)
    except Exception as e:  # noqa: BLE001
        db.rollback()
        logger.error("[CRON] user_session_retention failed: %s", e)
    finally:
        db.close()


@off_the_loop
def scheduler_run_retention_job():
    """Prune the run ledger so it never grows unbounded (some jobs fire every
    2-5 min). Keeps ~14 days — long enough to diagnose a weekend of runs."""
    db = SessionLocal()
    try:
        cutoff = datetime.now(timezone.utc) - timedelta(days=14)
        deleted = db.execute(
            text("DELETE FROM scheduler_job_runs WHERE recorded_at < :cutoff"),
            {"cutoff": cutoff},
        ).rowcount
        db.commit()
        logger.info("[CRON] scheduler_run_retention pruned %s old run rows", deleted or 0)
    except Exception as e:  # noqa: BLE001
        db.rollback()
        logger.error("[CRON] scheduler_run_retention failed: %s", e)
    finally:
        db.close()


@off_the_loop
def daily_task_generation_job():
    """
    Background job that runs daily at configured time.
    Generates tasks for all active patients.
    """
    logger.info(f"[CRON] Starting daily task generation at {datetime.now(timezone.utc)}")

    db = SessionLocal()
    try:
        task_scheduler = TaskSchedulerService(db)
        result = task_scheduler.generate_tasks_for_date(clinic_today())

        logger.info(
            f"[CRON] Generated {result['tasks_created']} tasks for {result['patients_processed']} patients"
        )

        if result["errors"]:
            for err in result["errors"]:
                logger.error(f"[CRON] Patient {err['patient_id']}: {err['error']}")

    except Exception as e:
        logger.error(f"[CRON] Task generation failed: {e}")
    finally:
        db.close()


@off_the_loop
def plan_start_activation_job():
    """Activate every delivered plan whose patient-chosen start date has come.

    Owner decision, 2026-10-01: the readiness review is gone, so a delivered
    plan becomes active on the date the patient chose with no doctor step
    (app/services/plan_activation.py). Choosing today activates at once; this
    job covers a date chosen ahead. Idempotent: an activated plan is no longer
    `delivered`, so a later run finds nothing to do.
    """
    from app.services.plan_activation import activate_due_plans

    db = SessionLocal()
    try:
        summary = activate_due_plans(db)
        if summary["activated"]:
            logger.info(
                "[CRON] plan_start_activation activated %d plan(s): %s",
                len(summary["activated"]),
                summary["activated"],
            )
        for err in summary["errors"]:
            logger.error(
                "[CRON] plan_start_activation plan %s: %s", err["plan_id"], err["error"]
            )
    except Exception as e:  # noqa: BLE001
        db.rollback()
        logger.error("[CRON] plan_start_activation failed: %s", e)
    finally:
        db.close()


@off_the_loop
def weekly_analytics_job():
    """
    Background job that runs weekly to aggregate analytics.
    H-09 FIX: Basic analytics aggregation implementation.
    """
    logger.info(f"[CRON] Starting weekly analytics aggregation at {datetime.now(timezone.utc)}")

    db = SessionLocal()
    try:
        from app.models.rehab_plan import RehabPlan
        from app.models.daily_task import DailyTask
        from sqlalchemy import func

        # Aggregate key metrics for the past week
        week_ago = datetime.now(timezone.utc) - timedelta(days=7)

        # Active patients (with approved plans)
        active_patients = (
            db.query(func.count(func.distinct(RehabPlan.patient_id)))
            .filter(RehabPlan.is_approved == True, RehabPlan.status == "active")
            .scalar()
            or 0
        )

        # Task completion rate this week
        total_tasks = (
            db.query(func.count(DailyTask.id))
            .filter(DailyTask.scheduled_date >= week_ago.date())
            .scalar()
            or 0
        )

        completed_tasks = (
            db.query(func.count(DailyTask.id))
            .filter(DailyTask.scheduled_date >= week_ago.date(), DailyTask.status == "completed")
            .scalar()
            or 0
        )

        completion_rate = (
            round((completed_tasks / total_tasks * 100), 1) if total_tasks > 0 else 0.0
        )

        # New plans generated this week
        new_plans = (
            db.query(func.count(RehabPlan.id)).filter(RehabPlan.created_at >= week_ago).scalar()
            or 0
        )

        logger.info(
            f"[CRON] Weekly analytics: "
            f"active_patients={active_patients}, "
            f"tasks={completed_tasks}/{total_tasks} ({completion_rate}%), "
            f"new_plans={new_plans}"
        )

    except Exception as e:
        logger.error(f"[CRON] Analytics aggregation failed: {e}")
    finally:
        db.close()


async def retraction_watchdog_job():
    """
    Background job: Scan all evidence PMIDs against PubMed retraction status.
    Runs weekly. Auto-suspends items citing retracted research.
    """
    logger.info(f"[CRON] Starting retraction watchdog scan at {datetime.now(timezone.utc)}")

    db = SessionLocal()
    try:
        from app.services.rehab.retraction_watchdog import RetractionWatchdog

        watchdog = RetractionWatchdog(db)
        result = await watchdog.run_full_scan()

        logger.info(
            f"[CRON] Retraction scan: {result['pmids_extracted']} PMIDs checked, "
            f"{result['retractions_found']} retractions found, "
            f"{result['items_suspended']} items suspended"
        )

        if result["retractions_found"] > 0:
            logger.warning(
                f"[CRON] ⚠️  RETRACTED EVIDENCE FOUND: {result['retractions_found']} studies. "
                f"Affected items auto-suspended. Doctor review required."
            )

    except PermissionAuthorityError:
        logger.error("[CRON] Retraction watchdog blocked: SOURCE_PERMISSION_REQUIRED; existing suspensions unchanged")
        # APScheduler must record an error, not a successful integrity check.
        raise
    except Exception as e:
        logger.error(f"[CRON] Retraction watchdog failed: {e}")
    finally:
        await db_in_thread(db.close)  # run_full_scan uses it only in the threadpool


@off_the_loop
def chain_verification_job():
    """Verify every evidence-ledger row's signature; a failure fails the run and alerts operators.

    The ledger's integrity fact is per row: ledger_signature = HMAC(signing key of
    signing_key_version, plan_hash) (app/services/rehab/evidence_ledger_integrity.py). Until
    2026-10-09 this job called a verifier written for a ledger that never existed (ordered by
    EvidenceLedger.id; the primary key is plan_id): every run raised AttributeError, an
    `except Exception` turned it into one log line, and the run ledger recorded "executed" (staging,
    04:00Z daily). A verification that did not run, or that found a bad row, now raises, so the run
    is recorded as an error, and every active operator gets one unresolved alert.
    """
    from app.services.rehab.evidence_ledger_integrity import verify_ledger_signatures

    logger.info(f"[CRON] Starting evidence ledger verification at {datetime.now(timezone.utc)}")
    db = SessionLocal()
    try:
        try:
            report = verify_ledger_signatures(db)
        except Exception as exc:
            _alert_ledger_verification_did_not_run(exc)
            raise
    finally:
        db.close()
    logger.info(f"[CRON] Evidence ledger verification: {report.summary()}")
    if report.ok:
        return report.checked
    _alert_evidence_ledger(
        f"evidence_ledger:sig={report.bad_signature[:20]}:key={report.unknown_key_version[:20]}",
        "Evidence ledger integrity failure",
        f"Plan audit rows whose signature does not verify: {report.summary()}. Preserve the "
        "database and its logs and find who changed the rows before resolving this alert.",
    )
    raise RuntimeError(f"evidence ledger integrity failure: {report.summary()}")


def _alert_ledger_verification_did_not_run(exc: BaseException) -> None:
    """Alert, then let the caller re-raise the verification's own error (an alert failure is logged)."""
    try:
        _alert_evidence_ledger(
            "evidence_ledger:verification_did_not_run",
            "Evidence ledger verification did not run",
            f"The evidence ledger could not be verified: {type(exc).__name__}: {exc}. "
            "Until it runs, a tampered plan audit row would go unnoticed.",
        )
    except Exception:  # noqa: BLE001 - the verification's own failure is what the job raises
        logger.exception("[CRON] the operator alert for the ledger verification failed")


def _alert_evidence_ledger(dedup_key: str, title: str, body: str) -> None:
    from app.services.operator_alert import alert_operators

    logger.error(f"[CRON] {title}: {body}")
    db = SessionLocal()
    try:
        alert_operators(db, dedup_key=dedup_key, title=title, body=body)
    finally:
        db.close()


async def evidence_cache_ingest_job():
    """
    P1-3 FIX: Weekly evidence cache pre-population.
    Runs bulk_ingest_common_conditions to cache PubMed evidence for
    the 30 most common rehab conditions. Without this, the evidence
    cache is empty and get_clinical_guideline always hits the
    hardcoded fallback.
    """
    logger.info(f"[CRON] Starting evidence cache ingest at {datetime.now(timezone.utc)}")

    db = SessionLocal()
    result: dict = {}
    try:
        from app.services.cached_evidence_store import bulk_ingest_common_conditions

        result = await bulk_ingest_common_conditions(db)

        logger.info(
            f"[CRON] Evidence cache ingest: "
            f"{result.get('conditions_processed', 0)} conditions, "
            f"{result.get('articles_cached', 0)} articles cached, "
            f"{result.get('errors', 0)} errors"
        )

    except Exception as e:
        logger.error(f"[CRON] Evidence cache ingest failed: {e}")
        result = {"articles_cached": 0, "errors": 1, "status": "failed", "exception": str(e)}
    finally:
        await db_in_thread(db.close)  # ingest_from_pubmed uses it only in the threadpool
    # A RUN THAT CACHED NOTHING IS NOT AN EXECUTED RUN. The swallowed exception
    # above and a 0-article result both let this coroutine return normally, so
    # the run ledger recorded "executed" for a cache that was still empty.
    # Raising here, after the session is closed, is what makes the APScheduler
    # listener record the run as an error.
    if int(result.get("articles_cached") or 0) == 0:
        raise RuntimeError(
            "evidence cache ingest cached no articles: "
            f"errors={result.get('errors')} status={result.get('status', 'failed')}"
        )


# Per spec §6 — slot → max card count. AdaptiveBurdenController reduces
# this per-patient at generation time.
_SLOT_DEFAULT_COUNTS = {
    "morning": 3,
    "midday": 2,
    "evening": 3,
}


async def patient_education_slot_job(slot: str = "morning"):
    """Generate personalised education cards per active patient.

    Engine delivers 3 slots/day per spec §6 (morning 08:00 / midday 13:00 /
    evening 19:00 local). Slot drives both timing and which content types
    the generator emits. AdaptiveBurdenController may reduce the count
    further when the patient is suffering or disengaged.
    """
    from app.db.database import SessionLocal
    from app.models.patient import Patient
    from app.services.patient_education_generator import generate_cards_for_patient

    target_count = _SLOT_DEFAULT_COUNTS.get(slot, 2)
    logger.info(
        "[CRON] patient_education_slot_job start slot=%s target_count=%d",
        slot,
        target_count,
    )
    # Three times a day on the application's event loop: every read, commit
    # and rollback runs in the threadpool. Plain ids, not rows: a rollback
    # expires every row in the session, and reading one would refresh it here.
    db = SessionLocal()
    try:
        patient_ids = await db_in_thread_released(
            db,
            lambda: [
                patient_id
                for (patient_id,) in db.query(Patient.id).filter(
                    Patient.enrollment_status.in_(("active", "enrolled"))
                )
            ],
        )
        ok = 0
        failed = 0
        for patient_id in patient_ids:
            try:
                await generate_cards_for_patient(db, patient_id, slot=slot, count=target_count)
                await db_in_thread(db.commit)
                ok += 1
            except Exception as exc:  # noqa: BLE001
                await db_in_thread(db.rollback)
                failed += 1
                logger.warning(
                    "[CRON] education slot=%s patient=%s failed: %s",
                    slot,
                    patient_id,
                    type(exc).__name__,
                )
        logger.info(
            "[CRON] patient_education_slot_job done slot=%s ok=%d failed=%d",
            slot,
            ok,
            failed,
        )
    finally:
        await db_in_thread(db.close)


async def ai_audit_chain_job():
    """Chain newly-written audit rows (tamper-evident ledgers).

    Covers BOTH chains: ai_audit_logs (clinical AI ledger) and audit_logs
    (security events: admin mutations, auth, PHI reads). The write paths
    create rows with NULL hash columns; this job is the SINGLE WRITER that
    links them into their hash chains shortly after they commit. Serialized
    across containers by per-chain Postgres advisory locks inside
    chain_pending_rows(), so running it on every instance is safe (non-leaders
    simply skip). No-op while the `audit_hash_chain` feature flag is OFF.

    Runs frequently (the chaining window is the only latency before a row is
    tamper-evident). chain_pending_rows() never raises into the scheduler.
    """
    import asyncio

    def _run():
        db = SessionLocal()
        try:
            from app.services.audit_chain import ALL_CHAINS, chain_pending_rows

            return {
                spec.label: chain_pending_rows(db, batch_limit=1000, spec=spec)
                for spec in ALL_CHAINS
            }
        finally:
            db.close()

    loop = asyncio.get_event_loop()
    results = await loop.run_in_executor(_executor, contextvars.copy_context().run, _run)
    for label, result in (results or {}).items():
        if result and result.get("chained"):
            logger.info(f"[CRON] audit chain {label}: linked {result['chained']} row(s)")


async def ai_audit_chain_verify_job():
    """Periodic integrity check of both audit hash chains.

    Distinct from chain_verification_job (which verifies the unrelated
    EvidenceLedger provenance chain). Recomputes every chained row and its
    linkage; logs an ERROR if any row is tampered or any link is broken so
    that monitoring/alerting can fire. Read-only — never mutates rows.
    """
    import asyncio

    def _run():
        db = SessionLocal()
        try:
            from app.services.audit_chain import ALL_CHAINS, chain_is_enabled, verify_chain

            if not chain_is_enabled(db):
                return None
            return [verify_chain(db, limit=20000, spec=spec) for spec in ALL_CHAINS]
        finally:
            db.close()

    loop = asyncio.get_event_loop()
    reports = await loop.run_in_executor(_executor, contextvars.copy_context().run, _run)
    if reports is None:
        # A VERIFICATION THAT DID NOT RUN IS NOT A PASS. With the flag off this
        # job returned quietly and the run ledger recorded "executed" for a
        # chain nobody had verified (the flag was never seeded on staging, so
        # this was every run). Say so at ERROR and fail the run.
        logger.error(
            "[CRON] AUDIT CHAIN NOT VERIFIED: the audit_hash_chain feature flag is OFF, "
            "so no row is being chained or verified. Seed/enable the flag."
        )
        raise RuntimeError("audit chain verification skipped: audit_hash_chain flag is OFF")
    failures = []
    for rep in reports or []:
        label = rep.get("table", "?")
        if rep.get("ok"):
            logger.info(
                f"[CRON] audit chain {label} verify OK: "
                f"{rep['chained']} chained, {rep['pending']} pending, "
                f"accounted breaks={rep.get('accounted_broken_link', [])} "
                f"accounted rewrites={rep.get('accounted_tampered', [])}"
            )
        else:
            logger.error(
                f"[CRON] AUDIT CHAIN INTEGRITY FAILURE ({label}): "
                f"tampered={_unaccounted(rep, 'tampered')} broken_link={_unaccounted(rep, 'broken_link')}"
            )
            failures.append(rep)
    if not failures:
        return
    # F-08: an integrity failure of the platform's own audit evidence is an OPERATOR ALERT, not a
    # log line (staging logged "broken_link=[1787, 1792]" twice a day and nobody was told). Every
    # active operator gets one unresolved in-app alert per distinct failure, and the run FAILS, so
    # the scheduler run ledger (GET /api/scheduler/runs) shows it too.
    # Database work stays off the event loop, like the verification itself.
    await loop.run_in_executor(
        _executor, contextvars.copy_context().run, _alert_audit_chain_failures, failures
    )
    raise RuntimeError(
        "audit chain integrity failure: "
        + "; ".join(
            f"{rep.get('table', '?')} tampered={_unaccounted(rep, 'tampered')} "
            f"broken_link={_unaccounted(rep, 'broken_link')}"
            for rep in failures
        )
    )


def _unaccounted(rep: dict, kind: str) -> list:
    """The ids of `kind` no operator has accounted for (NEW-2). A report without the
    accounting keys predates it: every id in it is unaccounted."""
    return list(rep.get(f"unaccounted_{kind}", rep.get(kind)) or [])


def _alert_audit_chain_failures(failures: list) -> None:
    from app.services.operator_alert import alert_operators

    db = SessionLocal()
    try:
        for rep in failures:
            table = rep.get("table", "?")
            tampered, broken = _unaccounted(rep, "tampered"), _unaccounted(rep, "broken_link")
            alert_operators(
                db,
                # One open alert per distinct defect: the same broken links are not re-sent each run.
                dedup_key=f"audit_chain:{table}:t={tampered[:20]}:b={broken[:20]}",
                title=f"Audit chain integrity failure: {table}",
                body=(
                    f"The hash chain of {table} does not verify. Tampered row ids: {tampered or 'none'}; "
                    f"broken links at ids: {broken or 'none'} (a broken link means the rows before it "
                    "were deleted or rewritten). Preserve the database and its logs, find who removed "
                    "or changed the rows, and when the cause is known record it with POST "
                    "/api/admin/audit-chain/acknowledge-break (a signed, chained record that "
                    "resolves this alert); any other break alerts again."
                ),
            )
    finally:
        db.close()


async def plan_job_retention_job():
    """Purge aged ``plan_generation_jobs`` rows (status-aware retention).

    Terminal jobs (approved/rejected/failed/cancelled) hold the full plan
    JSON in ``result_json`` long after anything reads them (an approved
    plan is copied into ``rehab_plans``); ``succeeded`` drafts are resumable
    until abandoned. Thresholds come from settings so they are tunable and
    never hardcoded. In-flight rows are never touched. Never raises into the
    scheduler.
    """
    import asyncio

    def _run():
        db = SessionLocal()
        try:
            from app.core.config import settings
            from app.services.plan_job_retention import (
                cleanup_plan_generation_jobs,
            )

            return cleanup_plan_generation_jobs(
                db,
                terminal_days=settings.PLAN_JOB_TERMINAL_RETENTION_DAYS,
                abandoned_draft_days=settings.PLAN_JOB_ABANDONED_DRAFT_DAYS,
            )
        finally:
            db.close()

    loop = asyncio.get_event_loop()
    try:
        result = await loop.run_in_executor(_executor, contextvars.copy_context().run, _run)
    except Exception as e:
        logger.error("[CRON] plan-job retention failed: %s", e)
        return
    if result and result.get("deleted_total"):
        logger.info(
            "[CRON] plan-job retention: purged %d row(s) (terminal=%d, drafts=%d)",
            result["deleted_total"],
            result["deleted_terminal"],
            result["deleted_abandoned_drafts"],
        )


async def media_preview_retention_job():
    """Delete expired preview bytes/leases even when a job is never reopened."""
    import asyncio

    def _run():
        from app.features.plan_generation.infrastructure.media_capacity import cleanup_expired_media

        db = SessionLocal()
        try:
            return cleanup_expired_media(db)
        finally:
            db.close()

    try:
        await asyncio.get_running_loop().run_in_executor(
            _executor, contextvars.copy_context().run, _run
        )
    except Exception:
        logger.exception("[CRON] media preview retention failed")


def start_on_scheduler_threads(sched) -> None:
    """Start ``sched`` so every database hop its jobs make runs on
    SCHEDULER_DB_EXECUTOR rather than the loop's default executor.

    A job runs in the context the scheduler was started in: AsyncIOScheduler
    schedules each wakeup with call_soon/call_later, which carry the current
    context, and creates each job's task from it. Setting hop_executor in a
    copy leaves the caller's context, the application lifespan's, untouched.
    """

    def start():
        hop_executor.set(SCHEDULER_DB_EXECUTOR)
        sched.start()

    contextvars.copy_context().run(start)


def _take_leader_lock():
    """The leader lock's session, held on the scheduler's pool, or None.

    The lock keeps its connection for the process's life, so it lives in the
    scheduler's reserved share, not the web pool. A process that does not get
    the lock closes that pool again: the budget reserves it once, for the leader.
    """
    # Session-level advisory locks outlive transactions. Keep one dedicated
    # connection, but do not leave an implicit ORM transaction open for the
    # entire scheduler lifetime. Closing/releasing ownership still follows the
    # explicit unlock path in shutdown_scheduler.
    lock_db = None
    try:
        lock_db = scheduler_engine().connect().execution_options(isolation_level="AUTOCOMMIT")
        if lock_db.execute(
            text("SELECT pg_try_advisory_lock(:lock_id)"), {"lock_id": _SCHEDULER_LOCK_ID}
        ).scalar():
            return lock_db
        logger.info("[CRON] Scheduler leader lock already held by another worker, skipping start")
    except Exception as e:
        logger.error(f"[CRON] Could not acquire scheduler leader lock: {e}")
    if lock_db is not None:
        lock_db.close()
    dispose_scheduler_engine()
    return None


def start_scheduler():
    """
    Start the background scheduler with all jobs.
    Call this from FastAPI startup event.
    """
    global _scheduler_lock_db

    # Allow explicit disable for non-leader workers/deploy environments.
    from app.core.config import settings

    if not settings.SCHEDULER_ENABLED:
        logger.info("[CRON] SCHEDULER_ENABLED=false -> scheduler disabled for this process")
        return

    if scheduler.running:
        logger.info("[CRON] Scheduler already running in this process, skipping duplicate start")
        return

    lock_db = _take_leader_lock()
    if lock_db is None:
        return

    _scheduler_lock_db = lock_db

    # Daily task generation at 6:00 AM (server time)
    scheduler.add_job(
        daily_task_generation_job,
        CronTrigger(hour=6, minute=0),
        id="daily_task_generation",
        name="Generate daily rehabilitation tasks",
        replace_existing=True,
    )

    # Delay startup task check by 60 seconds to allow healthcheck to pass first
    # This prevents the app from hitting the database during the container's healthcheck window
    scheduler.add_job(
        daily_task_generation_job,
        "date",  # Run once
        run_date=datetime.now(timezone.utc) + timedelta(seconds=60),  # Delayed start
        id="startup_task_check",
        name="Check/generate tasks on startup (delayed)",
        replace_existing=True,
    )

    # A delivered plan becomes active on its patient-chosen start date: hourly,
    # so a date chosen ahead activates within an hour of the clinic's midnight.
    scheduler.add_job(
        plan_start_activation_job,
        CronTrigger(minute=5),
        id="plan_start_activation",
        name="Activate delivered plans on their chosen start date",
        replace_existing=True,
    )

    # Weekly analytics every Sunday at midnight
    scheduler.add_job(
        weekly_analytics_job,
        CronTrigger(day_of_week="sun", hour=0, minute=0),
        id="weekly_analytics",
        name="Aggregate weekly analytics",
        replace_existing=True,
    )

    # Weekly retraction watchdog scan — Wednesdays at 3:00 AM
    scheduler.add_job(
        retraction_watchdog_job,
        CronTrigger(day_of_week="wed", hour=3, minute=0),
        id="retraction_watchdog",
        name="Scan PubMed for retracted evidence",
        replace_existing=True,
    )

    # Patient education cards — 3 slots per day per spec §6 (Uzbekistan GMT+5).
    # UTC hours below match local 08:00 / 13:00 / 19:00.
    scheduler.add_job(
        patient_education_slot_job,
        CronTrigger(hour=3, minute=0),
        id="patient_edu_morning",
        name="Generate morning patient education cards",
        kwargs={"slot": "morning"},
        replace_existing=True,
    )
    scheduler.add_job(
        patient_education_slot_job,
        CronTrigger(hour=8, minute=0),
        id="patient_edu_midday",
        name="Generate midday patient education cards",
        kwargs={"slot": "midday"},
        replace_existing=True,
    )
    scheduler.add_job(
        patient_education_slot_job,
        CronTrigger(hour=14, minute=0),
        id="patient_edu_evening",
        name="Generate evening patient education cards",
        kwargs={"slot": "evening"},
        replace_existing=True,
    )

    # v3.0: Weekly chain verification - Fridays at 4:00 AM
    scheduler.add_job(
        chain_verification_job,
        CronTrigger(day_of_week="fri", hour=4, minute=0),
        id="chain_verification",
        name="Verify evidence provenance chain integrity",
        replace_existing=True,
    )

    # S9: the weekly "evidence decay" scan is retired. It graded every cached article
    # by a fixed age (over 7 years "warn", over 12 "excluded") into decay_flags, which
    # nothing reads: a fixed evidence-age rule, not a judgement about this evidence.

    # Daily plan-generation job retention - 4:45 AM (low-traffic, unique slot)
    scheduler.add_job(
        media_preview_retention_job,
        CronTrigger(minute="*/15"),
        id="media_preview_retention",
        name="Remove expired demonstration previews and import leases",
        replace_existing=True,
    )
    scheduler.add_job(
        plan_job_retention_job,
        CronTrigger(hour=4, minute=45),
        id="plan_job_retention",
        name="Purge aged plan-generation jobs",
        replace_existing=True,
    )

    # P1-3 FIX: Weekly evidence cache pre-population - Sundays at 2:00 AM
    # user_sessions had no retention while the scheduler ledger and plan jobs
    # both did. Daily is ample for a table that only needs to shed finished rows.
    scheduler.add_job(
        user_session_retention_job,
        CronTrigger(hour=3, minute=20),
        id="user_session_retention",
        name="Prune expired and long-revoked user sessions",
        replace_existing=True,
    )

    scheduler.add_job(
        evidence_cache_ingest_job,
        CronTrigger(day_of_week="sun", hour=2, minute=0),
        id="evidence_cache_ingest",
        name="Pre-cache PubMed evidence for common conditions",
        replace_existing=True,
    )

    # P3 #16: Daily LLM cost-budget alert at 7:00 AM
    from app.services.cost_alert_job import daily_cost_alert_job

    scheduler.add_job(
        daily_cost_alert_job,
        CronTrigger(hour=7, minute=0),
        id="daily_cost_alert",
        name="Daily LLM cost-budget alert (Telegram)",
        replace_existing=True,
    )

    # ─── NOTIFICATION SYSTEM JOBS (v1.0) ─────────────────────────────
    from app.services.notification_jobs import (
        daily_task_reminder_job,
        education_micro_learning_job,
        adherence_nudge_job,
        plan_expiration_reminder_job,
        fear_reassurance_job,
        doctor_outcome_monitoring_job,
        documentation_check_job,
        eb_evidence_ingestion_job,
        doctor_journal_feed_ingestion_job,
        doctor_board_prep_generation_job,
        patient_education_midday_delivery_job,
        patient_education_evening_delivery_job,
        doctor_clinical_case_generation_job,
        cme_events_refresh_job,
        tier2_coalesce_dispatcher_job,
        doctor_digest_morning_dispatcher_job,
        doctor_digest_midday_dispatcher_job,
        doctor_digest_evening_dispatcher_job,
        adherence_critical_detector_job,
        mdt_meeting_starting_dispatcher_job,
        mdt_meeting_60min_reminder_job,
        mdt_meeting_24h_reminder_job,
        teleconsult_reminder_job,
        teleconsult_60min_reminder_job,
        push_retry_sweeper_job,
        critical_escalation_sweeper_job,
        patient_tomorrow_preview_job,
    )
    from app.services.missed_task_sweeper import missed_task_sweeper_job
    from app.services.missing_vitals_detector import missing_vitals_detector_job
    from app.services.notification_contextual import smart_contextual_notification_job
    from app.services.exercise_reminder_job import (
        exercise_missed_doctor_job,
        exercise_reminder_job,
    )
    from app.services.medication_reminder_job import medication_reminder_job
    from app.services.missed_dose_notifier_job import missed_dose_notifier_job

    # Patient: Daily task reminder at 6:15 AM (15 min after task generation)
    scheduler.add_job(
        daily_task_reminder_job,
        CronTrigger(hour=6, minute=15),
        id="daily_task_reminder",
        name="Send daily task reminder push notifications",
        replace_existing=True,
    )

    # Patient: Education micro-learning at 8:00 AM
    scheduler.add_job(
        education_micro_learning_job,
        CronTrigger(hour=8, minute=0),
        id="education_micro_learning",
        name="Send daily education micro-learning tips",
        replace_existing=True,
    )

    # Patient: Adherence nudge at 10:00 AM (check yesterday's missed)
    scheduler.add_job(
        adherence_nudge_job,
        CronTrigger(hour=10, minute=0),
        id="adherence_nudge",
        name="Send adherence nudge for missed sessions",
        replace_existing=True,
    )

    # Patient: Fear reassurance at 9:00 AM (chronic pain patients only)
    scheduler.add_job(
        fear_reassurance_job,
        CronTrigger(hour=9, minute=0),
        id="fear_reassurance",
        name="Send kinesiophobia reassurance messages",
        replace_existing=True,
    )

    # Patient+Doctor: Plan expiration check at 7:00 AM
    scheduler.add_job(
        plan_expiration_reminder_job,
        CronTrigger(hour=7, minute=0),
        id="plan_expiration_reminder",
        name="Check and notify about expiring plans",
        replace_existing=True,
    )

    # Doctor: Outcome monitoring weekly on Mondays at 8:00 AM
    scheduler.add_job(
        doctor_outcome_monitoring_job,
        CronTrigger(day_of_week="mon", hour=8, minute=0),
        id="doctor_outcome_monitoring",
        name="Check for patients with no improvement",
        replace_existing=True,
    )

    # Doctor: Documentation check weekly on Tuesdays at 9:00 AM
    scheduler.add_job(
        documentation_check_job,
        CronTrigger(day_of_week="tue", hour=9, minute=0),
        id="documentation_check",
        name="Check incomplete patient documentation",
        replace_existing=True,
    )

    # ─── EB EVIDENCE SYSTEM JOBS ─────────────────────────────────────
    # Weekly: Ingest new PubMed evidence for all specialties (Saturday 3AM)
    scheduler.add_job(
        eb_evidence_ingestion_job,
        CronTrigger(day_of_week="sat", hour=3, minute=0),
        id="eb_evidence_ingestion",
        name="Ingest PubMed evidence for doctor EB feed",
        replace_existing=True,
    )

    # NOTE: Standalone weekly EB digest dropped — folded into tier 3+4 digest_dispatcher
    # (runs 09:00 / 18:00 doctor-local). Content is still ingested separately by the
    # PubMed feed job below.

    # Weekly: Populate Doctor Journal Feed (Tab 1) on Saturdays at 4 AM
    scheduler.add_job(
        doctor_journal_feed_ingestion_job,
        CronTrigger(day_of_week="sat", hour=4, minute=0),
        id="doctor_journal_feed_ingestion",
        name="Ingest personalized PubMed articles for doctors",
        replace_existing=True,
    )

    # Daily: Generate Doctor Board Prep Questions (Morning Session) — generates at 07:30, ready by 08:00
    scheduler.add_job(
        doctor_board_prep_generation_job,
        CronTrigger(hour=7, minute=30),
        args=["morning_session"],
        id="doctor_board_prep_generation_morning",
        name="Generate adaptive board prep questions (morning)",
        replace_existing=True,
    )

    # Daily: Generate Doctor Board Prep Questions (Evening Session) — generates at 19:30, ready by 20:00
    scheduler.add_job(
        doctor_board_prep_generation_job,
        CronTrigger(hour=19, minute=30),
        args=["evening_session"],
        id="doctor_board_prep_generation_evening",
        name="Generate adaptive board prep questions (evening)",
        replace_existing=True,
    )

    # Patient: Smart contextual tips at 7:30 AM (medication timing, fasting, seasonal)
    scheduler.add_job(
        smart_contextual_notification_job,
        CronTrigger(hour=7, minute=30),
        id="smart_contextual_notification",
        name="Send smart contextual tips (medication, fasting, seasonal)",
        replace_existing=True,
    )

    # Patient: Medication reminders every 5 minutes — scans active meds'
    # dose_times against the current PRE/POST window. Tight cadence ensures
    # patients are notified within 5 min of the slot opening.
    scheduler.add_job(
        medication_reminder_job,
        "interval",
        minutes=5,
        id="medication_reminder",
        name="Check and send dose-slot medication reminders",
        replace_existing=True,
    )

    # Patient: Missed-dose nudge every 30 minutes — fires once a dose-slot
    # window has fully closed with no intake logged. One row per (med, slot,
    # day) is enforced inside the job, so the cadence only controls latency.
    scheduler.add_job(
        missed_dose_notifier_job,
        "interval",
        minutes=30,
        id="missed_dose_notifier",
        name="Nudge patients about dose slots that closed without intake",
        replace_existing=True,
    )

    # Patient: Exercise reminders every 15 minutes — fires the grouped nudge
    # once each of the patient's chosen times has passed with unfinished tasks.
    # One row per (patient, slot, day) is enforced inside the job.
    scheduler.add_job(
        exercise_reminder_job,
        "interval",
        minutes=15,
        id="exercise_reminder",
        name="Nudge patients about the check-in and unfinished exercises at their chosen times",
        replace_existing=True,
    )

    # Push delivery retry (v1096 §9). Every 5 minutes: a transient FCM/APNS
    # fault previously lost the push silently, because a failed attempt was
    # indistinguishable from one never made. Idempotent — the sweeper only
    # ever touches rows already parked at `retrying`.
    scheduler.add_job(
        push_retry_sweeper_job,
        "interval",
        minutes=5,
        id="push_retry_sweeper",
        name="Re-attempt push notifications whose delivery failed transiently",
        replace_existing=True,
    )

    # §18.9: the arm that closes the critical loop. Every 5 min, re-route
    # tier-1 alerts nobody acknowledged inside THEIR OWN deadline (15 min for
    # an emergency, 2 hours for a plan-safety review — never one universal
    # timeout, which §18.9 forbids by name). Before this job existed, a red
    # flag delivered to an off-duty doctor stayed unacknowledged indefinitely
    # and no query could even name the set of such rows.
    scheduler.add_job(
        critical_escalation_sweeper_job,
        "interval",
        minutes=5,
        id="critical_escalation_sweeper",
        name="Escalate unacknowledged critical alerts to a second recipient",
        replace_existing=True,
    )

    # §6 / §18.5: the previous-evening preview of tomorrow's approved plan.
    # HOURLY on purpose, not a single Tashkent cron — the job checks each
    # patient's LOCAL clock (users.timezone_name, v1096) and fires only inside
    # their own evening window, so one tick serves every timezone. Suppressed
    # entirely when tomorrow is empty.
    scheduler.add_job(
        patient_tomorrow_preview_job,
        "cron",
        minute=5,
        id="patient_tomorrow_preview",
        name="Evening preview of tomorrow's plan (patient-local)",
        replace_existing=True,
    )

    # Doctor: end-of-day summary (21:00 patient-local) of patients who left
    # exercises unfinished — one row per (patient, day). Explicit Tashkent TZ
    # so it fires at the patient day's end regardless of the host clock.
    scheduler.add_job(
        exercise_missed_doctor_job,
        CronTrigger(hour=21, minute=0, timezone=ZoneInfo("Asia/Tashkent")),
        id="exercise_missed_doctor",
        name="End-of-day: tell doctors which patients skipped exercises",
        replace_existing=True,
    )

    # ─── EDUCATION DELIVERY JOBS (PRD §6: 3×/day delivery) ──────────────
    # Morning slot already covered by education_micro_learning_job at 08:00

    # Patient: Education midday slot at 13:00
    scheduler.add_job(
        patient_education_midday_delivery_job,
        CronTrigger(hour=13, minute=0),
        id="patient_education_midday",
        name="Deliver midday education cards to patients",
        replace_existing=True,
    )

    # Patient: Education evening slot at 19:00
    scheduler.add_job(
        patient_education_evening_delivery_job,
        CronTrigger(hour=19, minute=0),
        id="patient_education_evening",
        name="Deliver evening education cards to patients",
        replace_existing=True,
    )

    # ─── DOCTOR CLINICAL CASES (PRD §7: weekly + twice-weekly refresh) ──
    # Weekly full generation — Sundays at 5:00 AM (after PubMed ingest at 4 AM)
    scheduler.add_job(
        doctor_clinical_case_generation_job,
        CronTrigger(day_of_week="sun", hour=5, minute=0),
        args=["weekly"],
        id="doctor_clinical_case_generation_weekly",
        name="Generate weekly clinical cases for all specialties",
        replace_existing=True,
    )

    # Wednesday puzzle refresh at 5:00 AM (mid-week new content)
    scheduler.add_job(
        doctor_clinical_case_generation_job,
        CronTrigger(day_of_week="wed", hour=5, minute=0),
        args=["puzzles"],
        id="doctor_clinical_case_generation_puzzles",
        name="Refresh diagnostic puzzles mid-week",
        replace_existing=True,
    )

    # ─── CME EVENTS MAINTENANCE (Weekly) ────────────────────────────────
    # Sundays at 01:00 AM — before board prep morning job
    scheduler.add_job(
        cme_events_refresh_job,
        CronTrigger(day_of_week="sun", hour=1, minute=0),
        id="cme_events_refresh",
        name="Refresh CME event statuses based on current date",
        replace_existing=True,
    )

    # NOTE: Doctor news (3×/day), clinical case delivery (2×/day) and standalone
    # CME weekly digest jobs deleted — replaced by unified tier 3+4 digest_dispatcher
    # that fires twice daily (morning + evening). Content generation jobs above
    # still produce items; the dispatcher batches them per doctor.

    # ─── TIER 2 COALESCE DISPATCHER (every 5 min) ───────────────────────
    scheduler.add_job(
        tier2_coalesce_dispatcher_job,
        "interval",
        minutes=5,
        id="tier2_coalesce_dispatcher",
        name="Flush coalesced tier 2 doctor notifications",
        replace_existing=True,
    )

    # ─── TIER 3+4 DIGEST DISPATCHERS (09:00 + 13:00 + 18:00 doctor-local) ─
    scheduler.add_job(
        doctor_digest_morning_dispatcher_job,
        CronTrigger(hour=9, minute=0),
        id="doctor_digest_morning_dispatcher",
        name="Send morning tier 3+4 digest to doctors",
        replace_existing=True,
    )
    # 13:00 matches the patient education engine's midday slot, so both sides
    # of the product agree on when "midday" is.
    scheduler.add_job(
        doctor_digest_midday_dispatcher_job,
        CronTrigger(hour=13, minute=0),
        id="doctor_digest_midday_dispatcher",
        name="Send midday tier 3+4 digest to doctors",
        replace_existing=True,
    )
    scheduler.add_job(
        doctor_digest_evening_dispatcher_job,
        CronTrigger(hour=18, minute=0),
        id="doctor_digest_evening_dispatcher",
        name="Send evening tier 3+4 digest to doctors",
        replace_existing=True,
    )

    # ─── MISSED-TASK SWEEPER (daily 17:30, before the detector) ─────────
    # Flips overdue pending daily tasks to 'missed' so the adherence detector
    # below has accurate missed rows to act on.
    scheduler.add_job(
        missed_task_sweeper_job,
        CronTrigger(hour=17, minute=30),
        id="missed_task_sweeper",
        name="Mark overdue pending daily tasks as missed",
        replace_existing=True,
    )

    # ─── ADHERENCE CRITICAL DETECTOR (daily 18:00) ──────────────────────
    scheduler.add_job(
        adherence_critical_detector_job,
        CronTrigger(hour=18, minute=0),
        id="adherence_critical_detector",
        name="Detect 3+ consecutive missed sessions → tier 2 push",
        replace_existing=True,
    )

    # ─── MISSING-VITALS DETECTOR (daily 21:00, end of day) ──────────────
    # Alerts the doctor + caregiver when an active-plan patient logged no
    # vital-sign reading today.
    scheduler.add_job(
        missing_vitals_detector_job,
        CronTrigger(hour=21, minute=0),
        id="missing_vitals_detector",
        name="Alert when an active-plan patient logged no vitals today",
        replace_existing=True,
    )

    # ─── MDT MEETING STARTING REMINDER (every 5 min) ────────────────────
    scheduler.add_job(
        mdt_meeting_starting_dispatcher_job,
        "interval",
        minutes=5,
        id="mdt_meeting_starting_dispatcher",
        name="MDT meeting 10-min start reminder (tier 1)",
        replace_existing=True,
    )
    scheduler.add_job(
        mdt_meeting_60min_reminder_job,
        "interval",
        minutes=5,
        id="mdt_meeting_60min_reminder",
        name="MDT meeting 1-hour start reminder (tier 1)",
        replace_existing=True,
    )
    scheduler.add_job(
        mdt_meeting_24h_reminder_job,
        "interval",
        minutes=5,
        id="mdt_meeting_24h_reminder",
        name="MDT meeting 24-hour start reminder (tier 1)",
        replace_existing=True,
    )

    # ─── TELECONSULT REMINDERS (every 5 min) ────────────────────────────
    scheduler.add_job(
        teleconsult_reminder_job,
        "interval",
        minutes=5,
        id="teleconsult_reminder",
        name="Teleconsult 10-min start reminder — patient push + doctor tier 1",
        replace_existing=True,
    )
    scheduler.add_job(
        teleconsult_60min_reminder_job,
        "interval",
        minutes=5,
        id="teleconsult_60min_reminder",
        name="Teleconsult 1-hour start reminder — patient push + doctor tier 1",
        replace_existing=True,
    )

    # ─── AI AUDIT HASH CHAIN (tamper-evident clinical ledger) ───────────
    # Single-writer chainer: links newly-written ai_audit_logs rows into the
    # hash chain. Serialized cross-container by advisory lock; no-op while the
    # audit_hash_chain flag is OFF. Frequent cadence keeps the pre-chain window
    # small. Backfills any historically-unchained rows on its first effective run.
    scheduler.add_job(
        ai_audit_chain_job,
        "interval",
        minutes=2,
        id="ai_audit_chain",
        name="Chain new AI audit-log rows (tamper-evident ledger)",
        replace_existing=True,
    )
    # Periodic integrity verification of the AI audit chain (distinct from the
    # EvidenceLedger chain_verification job). Logs ERROR on tamper/broken link.
    scheduler.add_job(
        ai_audit_chain_verify_job,
        CronTrigger(hour="*/6", minute=15),
        id="ai_audit_chain_verify",
        name="Verify AI audit-log hash chain integrity",
        replace_existing=True,
    )

    # Daily prune of the run ledger (keep it bounded).
    scheduler.add_job(
        scheduler_run_retention_job,
        CronTrigger(hour=4, minute=50),
        id="scheduler_run_retention",
        name="Prune the scheduler run ledger",
        replace_existing=True,
    )

    # Durable job-run observability: record every execution / error / miss to the
    # scheduler_job_runs ledger (queryable at GET /api/scheduler/runs), so a job
    # that silently dies or misfires leaves a durable signal, not just a log line.
    scheduler.add_listener(_on_job_event, _LEDGER_EVENTS)
    scheduler.add_listener(_on_job_submitted, EVENT_JOB_SUBMITTED)

    start_on_scheduler_threads(scheduler)
    logger.info("[CRON] Background scheduler started with jobs:")
    for job in scheduler.get_jobs():
        logger.info(f"  - {job.name} ({job.id})")


def stop_scheduler():
    """Stop the scheduler gracefully."""
    import asyncio

    global _scheduler_lock_db

    if scheduler.running:
        try:
            loop = asyncio.get_event_loop()
            if loop.is_closed():
                logger.warning("[CRON] Event loop already closed, skipping scheduler shutdown")
                return
        except RuntimeError:
            logger.warning("[CRON] No event loop available, skipping scheduler shutdown")
            return

        try:
            scheduler.shutdown(wait=False)
            logger.info("[CRON] Background scheduler stopped")
        except RuntimeError as e:
            if "Event loop is closed" in str(e):
                logger.warning("[CRON] Event loop closed during shutdown, ignoring")
            else:
                raise

    if _scheduler_lock_db is not None:
        try:
            _scheduler_lock_db.execute(
                text("SELECT pg_advisory_unlock(:lock_id)"), {"lock_id": _SCHEDULER_LOCK_ID}
            )
        except Exception as e:
            logger.warning(f"[CRON] Failed to release scheduler leader lock cleanly: {e}")
        finally:
            _scheduler_lock_db.close()
            _scheduler_lock_db = None
