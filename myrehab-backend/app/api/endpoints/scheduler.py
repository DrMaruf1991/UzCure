"""
Scheduler Endpoints with Rate Limiting
"""

import hmac
from fastapi import APIRouter, Depends, HTTPException, Header, BackgroundTasks, Request
from sqlalchemy.orm import Session
from datetime import date
from typing import Optional

from app.db.database import get_db
from app.api.deps import require_roles, get_current_clinic_id
from app.api.deps.patient_access import assert_patient_access
from app.services.task_scheduler import TaskSchedulerService
from app.core.rate_limit import limiter, SCHEDULER_LIMIT, ADMIN_LIMIT
from app.core.messages import get_message, MessageKey
from app.core.clinic_time import clinic_today
from app.core.db_thread import db_in_thread

from app.schemas.responses import TaskGenerationResponse

# ═══════════════════════════════════════════════════════════════════════
# LOW-06: SCALABILITY NOTE
# Current in-process scheduler (APScheduler/BackgroundScheduler) is
# suitable for ≤1,000 DAU on a single Ubuntu server instance.
# For higher scale: migrate to Celery + Redis/RabbitMQ for distributed
# task scheduling, or use external cron/scheduler infrastructure.
# ═══════════════════════════════════════════════════════════════════════


router = APIRouter()


def _skipped_response(job_id: str, refusal) -> dict:
    return {"status": "skipped", "job": job_id, "reason": str(refusal)}


def cron_job(job_id: str):
    """Mark an X-Cron-Secret route as the background job it is (N-6, owner decision F-11).

    An external cron caller is a background trigger like the in-process scheduler: the route runs
    inside the same scheduled-job marker (app/core/scheduled_llm_gate.py), so while
    SCHEDULED_LLM_JOBS_ENABLED is false llm_router refuses its paid calls before anything is sent
    or billed, and the route answers 200 {"status": "skipped"} instead of an error per item.
    """
    from app.core.scheduled_llm_gate import mark_scheduled_job

    def wrap(func):
        return mark_scheduled_job(func, job_id=f"cron:{job_id}", on_skip=_skipped_response)

    return wrap


@router.post("/generate-tasks", response_model=TaskGenerationResponse)
@limiter.limit(SCHEDULER_LIMIT)
def generate_daily_tasks(
    request: Request,
    target_date: Optional[str] = None,
    patient_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user=Depends(require_roles(["doctor", "admin"])),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Generate daily tasks for patients.
    Rate limited: 5 per minute

    Authorization (BFLA/IDOR fix):
      - With ``patient_id``: the caller must have access to THAT patient
        (doctor: an active assignment; clinic_admin: same clinic; the system
        admin is refused per patient and runs the unscoped batch instead).
      - Without ``patient_id``: this fans out across EVERY patient with an
        approved plan, so it is an admin-only batch operation (matching the
        admin-only ``/generate-tasks/background`` sibling). A doctor calling it
        unscoped would otherwise trigger system-wide, cross-clinic generation.
    """
    if patient_id is None:
        if getattr(current_user, "role", None) != "admin":
            raise HTTPException(
                status_code=403,
                detail="Unscoped task generation (all patients) is admin-only; "
                "pass a patient_id to generate for a specific patient.",
            )
    else:
        assert_patient_access(db, current_user, patient_id, clinic_id)

    try:
        target = date.fromisoformat(target_date) if target_date else clinic_today()
    except ValueError:
        raise HTTPException(status_code=400, detail=get_message(MessageKey.INVALID_DATE_FORMAT_YMD))

    scheduler = TaskSchedulerService(db)
    result = scheduler.generate_tasks_for_date(target, patient_id)

    return {
        "status": "success",
        "message": f"Generated {result['tasks_created']} tasks for {result['patients_processed']} patients",
        "details": result,
    }


@router.post("/generate-tasks/background", response_model=TaskGenerationResponse)
@limiter.limit(ADMIN_LIMIT)
def generate_tasks_background(
    request: Request,
    background_tasks: BackgroundTasks,
    target_date: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(require_roles(["admin"])),
):
    """
    Generate tasks in background (admin only).
    Rate limited: 30 per minute
    """
    try:
        target = date.fromisoformat(target_date) if target_date else clinic_today()
    except ValueError:
        raise HTTPException(status_code=400, detail=get_message(MessageKey.INVALID_DATE_FORMAT))

    def run_scheduler():
        scheduler = TaskSchedulerService(db)
        scheduler.generate_tasks_for_date(target)

    background_tasks.add_task(run_scheduler)
    return {"status": "scheduled", "message": "Task generation started in background"}


@router.get("/cron/daily-tasks", response_model=TaskGenerationResponse)
@cron_job("daily_tasks")
def cron_generate_tasks(
    db: Session = Depends(get_db), x_cron_secret: str = Header(..., alias="X-Cron-Secret")
):
    """
    Cron endpoint - secured by secret key (no rate limit for internal cron).
    """
    from app.core.config import settings

    cron_secret = settings.CRON_SECRET

    if not cron_secret:
        # Defensive: Settings validator already enforces this at startup.
        raise HTTPException(status_code=500, detail=get_message(MessageKey.CRON_SECRET_NOT_SET))

    if not hmac.compare_digest(
        str(x_cron_secret or ""), str(cron_secret or "")
    ):  # P2-3: moved from query param to header
        raise HTTPException(status_code=403, detail=get_message(MessageKey.INVALID_SECRET))

    scheduler = TaskSchedulerService(db)
    result = scheduler.generate_tasks_for_date(clinic_today())

    return {"status": "success", "result": result}


def _assert_cron_secret(supplied: str) -> None:
    """Shared guard for the cron-triggered endpoints below."""
    from app.core.config import settings

    cron_secret = settings.CRON_SECRET
    if not cron_secret:
        # Defensive: Settings validator already enforces this at startup.
        raise HTTPException(status_code=500, detail=get_message(MessageKey.CRON_SECRET_NOT_SET))
    if not hmac.compare_digest(str(supplied or ""), str(cron_secret or "")):
        raise HTTPException(status_code=403, detail=get_message(MessageKey.INVALID_SECRET))


@router.post("/cron/doctor-journal-feed")
@cron_job("doctor_journal_feed")
async def cron_ingest_doctor_journal_feed(
    x_cron_secret: str = Header(..., alias="X-Cron-Secret"),
    doctor_id: Optional[int] = None,
    specialty: Optional[str] = None,
    max_results: int = 10,
):
    """Run the doctor journal-feed ingestion now, instead of waiting for Saturday.

    The scheduled job runs weekly (`CronTrigger(day_of_week="sat", hour=4)`), so
    a change to how the feed is searched could not be observed on a live system
    for up to seven days. That is too slow to verify a fix against production,
    which is the only place it matters.

    Guarded by `X-Cron-Secret` — the same secret and constant-time comparison
    the daily-tasks cron endpoint uses. This spends LLM tokens and hits NCBI, so
    it must not be reachable without it.

    `doctor_id` scopes the run to one doctor. `specialty` searches as if that
    doctor held a different specialty, so a cardiology or radiology feed can be
    proven without editing anyone's profile.

    The response is the run's own report: for each doctor, the resolved
    specialty, the domain terms it expanded to, the societies included, the
    exact PubMed term sent, and `rehab_restricted` — which must be false for
    every non-rehabilitation specialty. Asserting on that is the point; a bare
    count cannot distinguish a correct feed from a rehab-locked one.
    """
    _assert_cron_secret(x_cron_secret)

    if max_results < 1 or max_results > 50:
        raise HTTPException(status_code=422, detail="max_results must be between 1 and 50")

    from app.services.notification_jobs import doctor_journal_feed_ingestion_job

    result = await doctor_journal_feed_ingestion_job(
        doctor_id=doctor_id,
        specialty_override=specialty,
        max_results=max_results,
    )
    return {"status": "success", "result": result}


@router.post("/cron/backfill-clinical-case-translations")
@cron_job("backfill_clinical_case_translations")
async def cron_backfill_clinical_case_translations(
    x_cron_secret: str = Header(..., alias="X-Cron-Secret"),
    limit: int = 10,
    case_id: Optional[int] = None,
):
    """Translate clinical cases that predate v1054.

    New cases are translated at generation time. The cases already in the table
    were written before the columns existed, so without this they would render
    English until they rotated out — which for `case_of_week` is never, since
    old weeks are kept.

    Same `X-Cron-Secret` guard and the same reason for it: this spends LLM
    tokens per case.

    Returns per-case outcomes including `rejected_reason`, so a case that could
    not be translated is visible rather than silently left English. A case
    whose translation fails validation is skipped, never partially written.
    """
    _assert_cron_secret(x_cron_secret)
    if limit < 1 or limit > 50:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 50")

    from app.db.database import SessionLocal
    from app.models.doctor_clinical_case import DoctorClinicalCase
    from app.services.clinical_case_translation import translate_clinical_case

    db = SessionLocal()
    results = []

    def _cases():
        q = db.query(DoctorClinicalCase)
        if case_id is not None:
            q = q.filter(DoctorClinicalCase.id == case_id)
        else:
            q = q.filter(DoctorClinicalCase.title_uz.is_(None))
        return q.limit(limit).all()

    try:
        for case in await db_in_thread(_cases):
            tr = await translate_clinical_case(
                title=case.title,
                content=case.content or {},
                specialty=case.specialty or "general",
                case_type=case.case_type,
            )
            if tr.get("title_uz") or tr.get("title_ru"):
                case.title_uz = tr.get("title_uz") or case.title_uz
                case.title_ru = tr.get("title_ru") or case.title_ru
                case.content_uz = tr.get("content_uz") or case.content_uz
                case.content_ru = tr.get("content_ru") or case.content_ru
                db.add(case)
            results.append(
                {
                    "case_id": case.id,
                    "title": case.title,
                    "translated_uz": bool(tr.get("title_uz")),
                    "translated_ru": bool(tr.get("title_ru")),
                    "rejected_reason": tr.get("rejected_reason"),
                }
            )
        await db_in_thread(db.commit)
    except Exception:
        await db_in_thread(db.rollback)
        raise
    finally:
        db.close()

    return {
        "status": "success",
        "result": {
            "processed": len(results),
            "translated": sum(1 for r in results if r["translated_uz"] or r["translated_ru"]),
            "cases": results,
        },
    }


@router.post("/cron/generate-clinical-cases")
@cron_job("generate_clinical_cases")
async def cron_generate_clinical_cases(
    x_cron_secret: str = Header(..., alias="X-Cron-Secret"),
    specialty: Optional[str] = None,
    mode: str = "puzzles",
):
    """Generate clinical cases now instead of waiting for the weekly cron.

    Same `X-Cron-Secret` guard and the same reason for it: each item is an LLM
    call.

    `specialty` restricts the run to one, which is the only way a generated
    item can be checked against production before the weekly job fires. Without
    it a change to the item format is unverifiable for up to seven days.

    `mode` is "puzzles" (one fresh item) or "weekly" (full set). Defaults to
    the cheaper one.

    Returns what was created, per specialty.
    """
    _assert_cron_secret(x_cron_secret)
    if mode not in ("weekly", "puzzles"):
        raise HTTPException(status_code=422, detail="mode must be 'weekly' or 'puzzles'")

    from app.services.notification_jobs import doctor_clinical_case_generation_job

    result = await doctor_clinical_case_generation_job(mode=mode, specialty=specialty)
    return {"status": "success", "result": result}


@router.get("/runs")
@limiter.limit(ADMIN_LIMIT)
def get_scheduler_runs(
    request: Request,
    limit: int = 100,
    job_id: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(require_roles(["admin"])),
):
    """Durable job-run observability for the in-process background scheduler.

    Returns a per-job summary (each job's most recent run: status, when, how long,
    and any error) plus the most recent individual runs. Answers the operational
    questions the old logs-only approach could not: did this job fire recently,
    did it succeed, and how long did it take. Admin-only.
    """
    from app.models.scheduler_job_run import SchedulerJobRun

    limit = max(1, min(int(limit), 500))
    q = db.query(SchedulerJobRun)
    if job_id:
        q = q.filter(SchedulerJobRun.job_id == job_id)
    recent = q.order_by(SchedulerJobRun.recorded_at.desc()).limit(limit).all()

    def _row(r):
        return {
            "job_id": r.job_id,
            "job_name": r.job_name,
            "status": r.status,
            "scheduled_run_time": r.scheduled_run_time.isoformat()
            if r.scheduled_run_time
            else None,
            "recorded_at": r.recorded_at.isoformat() if r.recorded_at else None,
            "duration_ms": r.duration_ms,
            "error": r.error,
        }

    # Per-job latest run (from the recent window — most-recent-first, so the first
    # seen per job_id is its latest).
    latest: dict = {}
    for r in recent:
        if r.job_id not in latest:
            latest[r.job_id] = _row(r)

    return {
        "summary": sorted(latest.values(), key=lambda x: x["job_id"]),
        "recent": [_row(r) for r in recent],
        "count": len(recent),
    }


@router.post("/cron/backfill-journal-briefings")
@cron_job("backfill_journal_briefings")
async def cron_backfill_journal_briefings(
    x_cron_secret: str = Header(..., alias="X-Cron-Secret"),
    limit: int = 10,
    feed_id: Optional[int] = None,
    dry_run: bool = False,
):
    """Rewrite journal-feed briefings written by the old, rehab-framed prompt.

    Fixing the prompt fixed nothing that already exists. The prompt runs only on
    NEWLY INGESTED rows, and ingestion dedupes by PMID, so re-running the feed
    job against production reported:

        pmids_returned: 10   ingested: 0   errors: 0

    Ten articles found, nothing written, every existing card still framing a
    cardiology guideline as rehabilitation. A green response meaning "nothing
    happened".

    Same `X-Cron-Secret` guard and the same reason for it as the other cron
    routes here: this spends LLM tokens per row.

    `dry_run=true` reports which rows WOULD be rewritten without calling the
    model or writing anything — run that first to see the size of the tail.

    The response carries `remaining`, so a caller can page through with repeated
    calls and know when it is finished, and per-row `outcome`/`reason`, so
    "nothing was stale" is distinguishable from "every model call failed".
    Both otherwise arrive as `rewritten: 0`.
    """
    _assert_cron_secret(x_cron_secret)
    if limit < 1 or limit > 50:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 50")

    from app.db.database import SessionLocal
    from app.workers.education_news_worker import backfill_journal_briefings

    db = SessionLocal()
    try:
        result = await backfill_journal_briefings(db, limit=limit, feed_id=feed_id, dry_run=dry_run)
        return {"status": "success", "result": result}
    finally:
        db.close()
