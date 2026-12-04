"""Redis-backed SMS queue + DB outbox helpers.

Public API (use these in endpoints):
    enqueue_sms(db, *, phone, template_name, template_params, dedupe_key)
        → Creates SMSJob in current transaction.
          Automatically pushes to Redis queue after db.commit() via SQLAlchemy
          after_commit event. No extra call needed from the caller.

Internal helpers (used by worker):
    create_sms_job(...)  — low-level row insert
    queue_sms_after_commit(job_id)  — Redis lpush, best-effort
    dispatch_sms_job(job_id)  — alias for queue_sms_after_commit
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import event as sa_event
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.sms_job import SMSJob

logger = logging.getLogger(__name__)

SMS_QUEUE_KEY = "sms:jobs"
SMS_DEAD_LETTER_KEY = "sms:dead_letter"

try:
    import redis
except Exception:  # pragma: no cover
    redis = None


# Redis is an optional fast-path here: when it is absent the worker still picks
# jobs up by polling the DB. Deployments without Redis (REDIS_URL keeps its
# `redis:6379` default on App Service) therefore work fine, but used to log a
# warning on EVERY send. Cache the outcome and re-probe on a cooldown so the
# fallback is announced once rather than once per OTP.
_REDIS_RETRY_SECONDS = 60.0
_redis_client = None
_redis_retry_after = 0.0
_redis_fallback_logged = False


def _mark_redis_unavailable(exc: Exception) -> None:
    global _redis_client, _redis_retry_after, _redis_fallback_logged
    _redis_client = None
    _redis_retry_after = time.monotonic() + _REDIS_RETRY_SECONDS
    if not _redis_fallback_logged:
        logger.warning(
            "[SMS Async] Redis unavailable (%s); SMS jobs will be delivered via the "
            "worker's DB polling. Further Redis warnings suppressed (re-probing every %ds).",
            exc,
            int(_REDIS_RETRY_SECONDS),
        )
        _redis_fallback_logged = True


def _get_redis_client():
    global _redis_client, _redis_retry_after, _redis_fallback_logged
    if redis is None:
        return None
    if not os.getenv("REDIS_URL"):
        # Not configured (P2-T11 fix round 1): never dial the settings
        # default (redis:6379), not even on the 60 s cooldown re-probe.
        return None
    if _redis_client is not None:
        return _redis_client
    if time.monotonic() < _redis_retry_after:
        return None
    try:
        client = redis.from_url(settings.build_redis_url(), decode_responses=True)
        # from_url is lazy and never connects, so an unreachable Redis would look
        # healthy here and only fail later on lpush. Force one round-trip.
        client.ping()
        _redis_client = client
        _redis_fallback_logged = False
        return client
    except Exception as exc:
        _mark_redis_unavailable(exc)
        return None


# ─── Public API ──────────────────────────────────────────────────────────────


def enqueue_sms(
    db: Session,
    *,
    phone: str,
    template_name: str,
    template_params: dict,
    dedupe_key: Optional[str] = None,
    max_attempts: Optional[int] = None,
) -> None:
    """Schedule an SMS for delivery after the current transaction commits.

    Creates an SMSJob row within the current transaction, then registers a
    one-shot SQLAlchemy ``after_commit`` callback that pushes the job ID to
    Redis.  If Redis is unavailable the job stays in DB and the polling worker
    picks it up.

    Template name is validated against the registry at call time; raises
    ``ValueError`` for unknown templates so callers fail early.

    Example:
        enqueue_sms(
            db,
            phone="+998901234567",
            template_name="account_setup_link",
            template_params={"url": setup_url},
            dedupe_key=f"setup:{user.id}:{token}",
        )
        db.commit()   # ← SMS is dispatched automatically here
    """
    from app.services.sms_templates import template_exists

    if not template_exists(template_name):
        raise ValueError(f"Unknown SMS template: '{template_name}'")

    job = create_sms_job(
        db,
        phone=phone,
        template_name=template_name,
        template_params=template_params,
        dedupe_key=dedupe_key,
        max_attempts=max_attempts,
    )
    job_id = job.id

    # One-shot listener: fires after commit exactly once (once=True handles safe removal).
    def _after_commit_dispatch(session: Session) -> None:
        queue_sms_after_commit(job_id)

    try:
        # once=True: SQLAlchemy auto-removes the listener after first fire,
        # without mutating the listener deque during iteration.
        sa_event.listen(db, "after_commit", _after_commit_dispatch, once=True)
    except Exception:
        # db is not a real SQLAlchemy Session (e.g., lightweight test stub).
        # Dispatch immediately as best-effort fallback.
        queue_sms_after_commit(job_id)


# ─── Internal helpers ────────────────────────────────────────────────────────


def create_sms_job(
    db: Session,
    *,
    phone: str,
    message: Optional[str] = None,
    template_name: Optional[str] = None,
    template_params: Optional[dict] = None,
    dedupe_key: Optional[str] = None,
    max_attempts: Optional[int] = None,
) -> SMSJob:
    """Insert an SMSJob outbox row in the current transaction.

    For sensitive data (OTP, passwords) pass only template_name + template_params;
    the message is generated at send-time and the params are cleared after send.
    """
    if dedupe_key:
        existing = db.query(SMSJob).filter(SMSJob.dedupe_key == dedupe_key).first()
        if existing:
            return existing

    now = datetime.now(timezone.utc)

    params_json: Optional[str] = None
    if template_params:
        try:
            params_json = json.dumps(template_params, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            logger.warning("[SMS Async] Could not serialize template_params: %s", exc)
            params_json = None

    job = SMSJob(
        phone=phone,
        message=message,
        template_name=template_name,
        template_params=params_json,
        status="queued",
        attempts=0,
        max_attempts=max_attempts or settings.SMS_MAX_ATTEMPTS,
        next_retry_at=now,
        dedupe_key=dedupe_key,
    )
    db.add(job)
    db.flush()
    return job


def queue_sms_after_commit(job_id: int) -> None:
    """Best-effort Redis push. Non-fatal on failure — worker polls DB as fallback."""
    ok = dispatch_sms_job(job_id)
    if not ok:
        logger.info("[SMS Async] Job %s left queued in DB for worker polling fallback", job_id)


def dispatch_sms_job(job_id: int) -> bool:
    """Push sms job id onto Redis queue. Returns True on success."""
    client = _get_redis_client()
    if client is None:
        return False
    try:
        client.lpush(SMS_QUEUE_KEY, json.dumps({"job_id": int(job_id)}))
        return True
    except Exception as exc:  # pragma: no cover
        # Drop the cached client so the next send re-probes rather than raising
        # again; the job stays queued in the DB for the worker to pick up.
        _mark_redis_unavailable(exc)
        return False


def count_stuck_jobs(db: Session, older_than_minutes: int) -> int:
    """Queued jobs that came due more than *older_than_minutes* ago.

    A healthy worker claims a due job within a poll interval (~1s), so a non-zero
    count means the queue is not being drained — the signature of a wedged or
    absent worker. Used by /health so that failure alarms instead of being
    discovered only when a user reports a missing OTP.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=max(1, older_than_minutes))
    return int(
        db.query(func.count(SMSJob.id))
        .filter(SMSJob.status == "queued", SMSJob.next_retry_at <= cutoff)
        .scalar()
        or 0
    )


def get_queue_stats(db: Session) -> dict:
    """Return SMS queue health stats for monitoring.

    HIPAA NOTE: Phone numbers are never included in the output.
    """
    rows = db.query(SMSJob.status, func.count(SMSJob.id).label("cnt")).group_by(SMSJob.status).all()
    by_status: dict[str, int] = {row.status: row.cnt for row in rows}

    today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    sent_today: int = (
        db.query(func.count(SMSJob.id))
        .filter(SMSJob.status == "sent", SMSJob.sent_at >= today_start)
        .scalar()
        or 0
    )

    redis_queue_depth: int = 0
    dead_letter_depth: int = 0
    client = _get_redis_client()
    if client is not None:
        try:
            redis_queue_depth = int(client.llen(SMS_QUEUE_KEY) or 0)
            dead_letter_depth = int(client.llen(SMS_DEAD_LETTER_KEY) or 0)
        except Exception as exc:  # pragma: no cover
            logger.warning("[SMS Async] Redis llen failed: %s", exc)

    return {
        "queued": by_status.get("queued", 0),
        "processing": by_status.get("processing", 0),
        "sent": by_status.get("sent", 0),
        "failed": by_status.get("failed", 0),
        "dead_letter": by_status.get("dead_letter", dead_letter_depth),
        "sent_today": sent_today,
        "redis_queue_depth": redis_queue_depth,
    }
