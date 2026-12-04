"""SMS worker: consumes Redis queue and delivers SMS jobs with retry."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.database import SessionLocal
from app.models.sms_job import SMSJob
from app.services.sms_async import SMS_DEAD_LETTER_KEY, SMS_QUEUE_KEY
from app.services.sms_service import sms_service
from app.services.sms_templates import render_sms

# ---------------------------------------------------------------------------
# Token-bucket rate limiter: max 10 SMS/second (Eskiz API limit)
# ---------------------------------------------------------------------------
_SMS_RATE_LIMIT = 10
_SMS_RATE_WINDOW = 1.0
_send_timestamps: deque[float] = deque()

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Liveness: the poll loop stamps _last_progress_at every iteration. A watchdog
# thread aborts the process if that stops advancing.
#
# Motivating incident (2026-07-23): the worker logged its startup lines and then
# went silent for ~15 minutes. It never crashed (start.sh's respawn loop would
# have re-logged startup) and never errored — it simply stopped draining the
# queue, so real OTPs sat "queued" while /auth/register kept returning 200. A
# worker that only logs on activity cannot be distinguished from an idle one,
# so nothing detected it until a human noticed no SMS arrived.
# ---------------------------------------------------------------------------
_last_progress_at: float = time.monotonic()
_progress_lock = threading.Lock()


def _mark_progress() -> None:
    global _last_progress_at
    with _progress_lock:
        _last_progress_at = time.monotonic()


def _seconds_since_progress() -> float:
    with _progress_lock:
        return time.monotonic() - _last_progress_at


def _start_watchdog(
    timeout_seconds: int,
    stop_event: threading.Event | None = None,
) -> threading.Thread | None:
    """Abort the process if the poll loop stalls, so start.sh can respawn it.

    os._exit is deliberate: a wedged loop is typically blocked in a C-level call
    (socket read with no timeout), where neither an exception nor sys.exit from
    another thread would unstick it. Exiting non-zero makes start.sh's supervisor
    log the restart instead of failing silently.

    *stop_event* shuts the thread down cleanly. Callers that do not own the whole
    process — tests especially — MUST pass one: a watchdog left running past its
    caller will eventually see no progress and take the process down with it.
    """
    if timeout_seconds <= 0:
        logger.warning("[SMS Worker] watchdog disabled (SMS_WORKER_WATCHDOG_SECONDS=0)")
        return None

    stopper = stop_event or threading.Event()

    def _watch() -> None:
        check_interval = max(1, min(30, timeout_seconds // 2))
        # wait() returns True once stopped, False on timeout → keep checking.
        while not stopper.wait(check_interval):
            stalled_for = _seconds_since_progress()
            if stalled_for > timeout_seconds:
                logger.critical(
                    "[SMS Worker] WATCHDOG: no loop progress for %.0fs (limit %ds) — "
                    "aborting so the supervisor restarts a healthy worker",
                    stalled_for,
                    timeout_seconds,
                )
                os._exit(1)

    thread = threading.Thread(target=_watch, name="sms-worker-watchdog", daemon=True)
    thread.start()
    logger.info("[SMS Worker] watchdog armed (stall limit %ds)", timeout_seconds)
    return thread


def _rate_limit_wait() -> None:
    now = time.monotonic()
    while _send_timestamps and _send_timestamps[0] <= now - _SMS_RATE_WINDOW:
        _send_timestamps.popleft()
    if len(_send_timestamps) >= _SMS_RATE_LIMIT:
        oldest = _send_timestamps[0]
        sleep_for = _SMS_RATE_WINDOW - (now - oldest) + 0.001
        if sleep_for > 0:
            time.sleep(sleep_for)
    _send_timestamps.append(time.monotonic())


try:
    import redis
except Exception:  # pragma: no cover
    redis = None


def _redis_client():
    if redis is None:
        return None
    if not os.getenv("REDIS_URL"):
        # Not configured (P2-T11 fix round 1): never dial the settings
        # default (redis:6379); the DB-poll fallback below handles this.
        return None
    try:
        redis_url = settings.build_redis_url()
        client = redis.from_url(redis_url, decode_responses=True)
        # from_url is LAZY — it never actually connects, so an unreachable Redis
        # (e.g. none is provisioned, as on Azure App Service where REDIS_URL still
        # defaults to redis:6379) would look "available" and then every command in
        # the loop would raise. Force one real round-trip here so the caller
        # cleanly gets None and runs the DB-poll fallback instead of erroring
        # every iteration.
        client.ping()
        return client
    except Exception as exc:
        logger.warning("[SMS Worker] Redis unavailable (%s); using DB-poll fallback", exc)
        return None


def _next_retry_delay(attempt: int) -> int:
    base = max(1, int(settings.SMS_RETRY_BASE_SECONDS))
    return base * (2 ** max(0, attempt - 1))


def _claim_due_jobs(db: Session, limit: int = 100) -> list[int]:
    now = datetime.now(timezone.utc)
    rows = (
        db.query(SMSJob.id)
        .filter(SMSJob.status == "queued", SMSJob.next_retry_at <= now)
        .order_by(SMSJob.created_at.asc())
        .limit(limit)
        .all()
    )
    return [int(r[0]) for r in rows]


async def _deliver_sms(
    phone: str,
    message: str | None,
    template_name: str | None,
    template_params: str | None,
) -> dict:
    """Expand template (in memory, never stored) and send via provider."""
    if template_name and not message:
        params: dict = {}
        if template_params:
            try:
                params = json.loads(template_params)
            except Exception:
                pass

        try:
            message = render_sms(template_name, params)
        except ValueError as exc:
            logger.error("[SMS Worker] Template error for '%s': %s", template_name, exc)
            return {"success": False, "error": str(exc)}

    if not message:
        return {"success": False, "error": "No message or template provided"}

    # Pass the template name through: a moderated provider needs it to attach the
    # right approved templateId. Without it the provider can only text-match, which
    # recognises the OTP copy alone — that is why account_setup_link dead-lettered.
    return await sms_service.send_sms(phone, message, template_name)


def _move_to_dead_letter(job_id: int) -> None:
    if redis is None:
        return
    if not os.getenv("REDIS_URL"):
        return
    try:
        import redis as _redis_mod

        client = _redis_mod.from_url(settings.build_redis_url(), decode_responses=True)
        client.lpush(SMS_DEAD_LETTER_KEY, str(job_id))
    except Exception as exc:  # pragma: no cover
        logger.warning("[SMS Worker] Could not push job %s to dead-letter: %s", job_id, exc)


def process_sms_job(job_id: int) -> None:
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        # Atomic claim: flip queued->processing (and bump attempts) with a single
        # conditional UPDATE. The row-level lock on the matching row serializes
        # concurrent workers, so if the app ever runs on more than one instance —
        # or a second poller races the same id — exactly one worker's UPDATE
        # matches; the others see 0 rows affected and bail. This is what keeps the
        # in-container background worker correct under horizontal scale-out. It
        # also subsumes the old early-return guards: a job that is already
        # sent/failed/dead_letter, or not yet due, simply won't match the filter.
        claimed = (
            db.query(SMSJob)
            .filter(
                SMSJob.id == job_id,
                SMSJob.status == "queued",
                SMSJob.next_retry_at <= now,
            )
            .update(
                {"status": "processing", "attempts": SMSJob.attempts + 1},
                synchronize_session=False,
            )
        )
        db.commit()
        if not claimed:
            return

        job = db.query(SMSJob).filter(SMSJob.id == job_id).first()
        if not job:
            return

        _rate_limit_wait()

        result = asyncio.run(
            _deliver_sms(job.phone, job.message, job.template_name, job.template_params)
        )
        success = bool(result.get("success"))
        max_attempts = int(job.max_attempts or settings.SMS_MAX_ATTEMPTS)

        if success:
            job.status = "sent"
            job.sent_at = datetime.now(timezone.utc)
            job.provider_request_id = (
                result.get("request_id") or result.get("message_id") or result.get("id")
            )
            job.provider_response = json.dumps(result, ensure_ascii=False)
            job.last_error = None
            # SECURITY: clear sensitive params after successful send
            job.template_params = None
            # Log successes too, not just failures: without this a healthy worker
            # is silent, so "no SMS logs" is ambiguous between working and wedged.
            # HIPAA NOTE: never log the phone number or the rendered message.
            logger.info(
                "[SMS Worker] Job %s sent on attempt %d/%d (provider_request_id=%s)",
                job_id,
                job.attempts,
                max_attempts,
                job.provider_request_id or "none",
            )
        else:
            job.provider_response = json.dumps(result, ensure_ascii=False)
            job.last_error = str(result.get("error") or "SMS send failed")
            if job.attempts < max_attempts:
                delay = _next_retry_delay(job.attempts)
                job.status = "queued"
                job.next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=delay)
                logger.warning(
                    "[SMS Worker] Job %s failed (attempt %d/%d), retry in %ds: %s",
                    job_id,
                    job.attempts,
                    max_attempts,
                    delay,
                    job.last_error,
                )
            else:
                job.status = "dead_letter"
                logger.error(
                    "[SMS Worker] Job %s → dead-letter after %d/%d attempts: %s",
                    job_id,
                    job.attempts,
                    max_attempts,
                    job.last_error,
                )
                db.commit()
                _move_to_dead_letter(job_id)
                return

        db.commit()

    except Exception as exc:  # pragma: no cover
        logger.error("[SMS Worker] process job %s failed: %s", job_id, exc)
        try:
            # Requeue so the job is not stuck in "processing" forever
            job = db.query(SMSJob).filter(SMSJob.id == job_id).first()
            if job and job.status == "processing":
                max_attempts = int(getattr(job, "max_attempts", None) or settings.SMS_MAX_ATTEMPTS)
                if int(job.attempts or 0) < max_attempts:
                    delay = _next_retry_delay(int(job.attempts or 1))
                    job.status = "queued"
                    job.next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=delay)
                    job.last_error = str(exc)
                else:
                    job.status = "dead_letter"
                    job.last_error = str(exc)
                db.commit()
        except Exception:  # pragma: no cover
            db.rollback()
    finally:
        db.close()


def run_worker_forever() -> None:
    logger.info("[SMS Worker] starting with Redis=%s", settings.REDIS_URL)
    client = _redis_client()
    if client is None:
        logger.warning("[SMS Worker] Redis unavailable, running DB-poll fallback")

    poll_interval = max(1, int(settings.SMS_WORKER_POLL_INTERVAL))
    heartbeat_interval = max(0, int(settings.SMS_WORKER_HEARTBEAT_SECONDS))
    _mark_progress()
    _start_watchdog(int(settings.SMS_WORKER_WATCHDOG_SECONDS))

    last_heartbeat = time.monotonic()
    processed_since_heartbeat = 0

    while True:
        try:
            db = SessionLocal()
            try:
                due_ids = _claim_due_jobs(db, limit=200)
            finally:
                db.close()

            # A completed poll is the unit of progress the watchdog measures: it
            # proves the DB round-trip returned, which is where a wedge would hang.
            _mark_progress()

            if heartbeat_interval and (time.monotonic() - last_heartbeat) >= heartbeat_interval:
                logger.info(
                    "[SMS Worker] alive — %d due now, %d processed in last %.0fs",
                    len(due_ids),
                    processed_since_heartbeat,
                    time.monotonic() - last_heartbeat,
                )
                last_heartbeat = time.monotonic()
                processed_since_heartbeat = 0

            if client is not None:
                try:
                    for due_id in due_ids:
                        client.lpush(SMS_QUEUE_KEY, json.dumps({"job_id": due_id}))

                    payload = client.brpop(SMS_QUEUE_KEY, timeout=poll_interval)
                    if payload:
                        _, raw = payload
                        data = json.loads(raw)
                        process_sms_job(int(data["job_id"]))
                        processed_since_heartbeat += 1
                        _mark_progress()
                        continue
                except Exception as exc:
                    # Redis dropped mid-run. Stop using it and fall through to DB
                    # polling for this and every subsequent iteration, rather than
                    # aborting the loop (which previously left jobs undelivered).
                    logger.warning("[SMS Worker] Redis path failed (%s); switching to DB-poll", exc)
                    client = None

            for due_id in due_ids[:50]:
                process_sms_job(due_id)
                processed_since_heartbeat += 1
                _mark_progress()

            time.sleep(poll_interval)
        except KeyboardInterrupt:  # pragma: no cover
            logger.info("[SMS Worker] stopped by signal")
            break
        except Exception as exc:  # pragma: no cover
            logger.error("[SMS Worker] loop error: %s", exc)
            time.sleep(2)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_worker_forever()
