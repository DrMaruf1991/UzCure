"""Immutable submission deadlines and terminal expiry without decrypting clinical data.

The deadline is job identity metadata. A claim/retry never changes it. Expiry
retains checkpoints and call receipts; it publishes no clinical result.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from sqlalchemy import and_, func, or_

from app.features.plan_generation.application.dispatch_budget import generation_deadline_seconds
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_episode import FAILURE_VALIDATION
from app.models.plan_generation_job import PlanGenerationJob

EXPIRED_CODE = "GENERATION_DEADLINE_EXPIRED"
EXPIRED_MESSAGE = "Generation did not finish within the submission time limit."


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def parse_deadline(value: Any) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError("Generation deadline must be an absolute timezone-aware timestamp")
    return utc(value)


def deadline_for_row(row: Any) -> datetime:
    if row.generation_deadline_at is not None:
        return utc(row.generation_deadline_at)
    # Legacy rows have no submission stamp. Creation is the earliest durable
    # timestamp available; never substitute the latest claim or retry.
    return utc(row.created_at) + timedelta(seconds=generation_deadline_seconds())


def expired_predicate(db: Any, *, now: datetime | None = None):
    # clock_timestamp, unlike PostgreSQL now(), advances inside a transaction
    # and when an UPDATE has waited for a lock. SQLite is only the test dialect.
    instant = now or datetime.now(timezone.utc)
    if now is None and db.get_bind().dialect.name == "postgresql":
        instant = func.clock_timestamp()
    return or_(
        and_(PlanGenerationJob.generation_deadline_at.is_not(None),
             PlanGenerationJob.generation_deadline_at <= instant),
        and_(PlanGenerationJob.generation_deadline_at.is_(None),
             PlanGenerationJob.created_at <= instant - timedelta(seconds=generation_deadline_seconds())),
    )


def expire_due_jobs(db: Any, *, job_id: str | None = None,
                    statuses: tuple[str, ...] = ("queued", "running"),
                    guard: Iterable[Any] = (), now: datetime | None = None,
                    limit: int = 500) -> list[str]:
    """Settle visible expired jobs under row locks; caller commits the transaction.

    Only routing/state/time columns are read. RLS and caller fences still apply.
    SKIP LOCKED keeps the dispatcher independent of a busy result transaction.
    """
    filters = [PlanGenerationJob.status.in_(statuses), expired_predicate(db, now=now), *guard]
    if job_id is not None:
        filters.append(PlanGenerationJob.id == job_id)
    rows = (db.query(PlanGenerationJob.id, PlanGenerationJob.status, PlanGenerationJob.progress_step)
            .filter(*filters).order_by(PlanGenerationJob.id)
            .with_for_update(skip_locked=job_id is None).limit(limit).all())
    settled = []
    for identity, status, step in rows:
        changed = (db.query(PlanGenerationJob).filter(
            PlanGenerationJob.id == identity, PlanGenerationJob.status == status,
            expired_predicate(db, now=now), *guard).update({
                "status": "failed",
                "error_code": EXPIRED_CODE, "error_message": EXPIRED_MESSAGE,
                "failure_class": FAILURE_VALIDATION, "completed_at": now or datetime.now(timezone.utc),
            }, synchronize_session=False))
        if changed:
            db.add(PlanGenerationEvent(job_id=identity, from_state=status, to_state="failed",
                event_type="generation_deadline_expired", meta={"code": EXPIRED_CODE, "stopped_at_step": step}))
            # The sweep is a terminal write like any other: the clinical
            # projection settles with it (staging 47e0 kept 3 stages `active`
            # on a failed job because only the worker's writes did this).
            from .clinical_stages import finish_clinical_stage
            finish_clinical_stage(db, str(identity), "failed")
            # The wait path released its worker claim before expiry. Preserve
            # paid receipt accounting in this same scoped terminal transaction.
            from .usage_reconciliation import reconcile_terminal_job_summary
            reconcile_terminal_job_summary(db, job_id=str(identity))
            settled.append(str(identity))
    return settled
