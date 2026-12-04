"""Separate durable cooperative continuations from interrupted worker claims."""

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from app.features.plan_generation.application.generation_condition import MANUAL_RETRY_EVENT
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob

MAX_BOUNDARY_CONTINUATIONS = 8
MAX_BOUNDARY_JOB_SECONDS = 2700
BOUNDARY_EVENT = "continued_at_budget_boundary"
SHUTDOWN_RELEASE_EVENT = "released_for_shutdown"
# The job waited for the AI service (jobs/ai_service_wait.WAIT_EVENT).
WAIT_EVENT = "waiting_for_ai_service"
# Claims that were not the job's fault: a cooperative handoff, a clean release
# at shutdown, a doctor's retry, a wait for the AI service. None of them counts
# against the stale-claim budget; three routine deploys used to fail a good job
# (review F7).
FREE_CLAIM_EVENTS = (BOUNDARY_EVENT, SHUTDOWN_RELEASE_EVENT, MANUAL_RETRY_EVENT, WAIT_EVENT)


def free_claims_expression():
    """Correlated count of FREE_CLAIM_EVENTS, for a fenced UPDATE's WHERE."""
    return (
        select(func.count(PlanGenerationEvent.id))
        .where(
            PlanGenerationEvent.job_id == PlanGenerationJob.id,
            PlanGenerationEvent.event_type.in_(FREE_CLAIM_EVENTS),
        )
        .correlate(PlanGenerationJob)
        .scalar_subquery()
    )


def free_claims(db, job_id: str) -> int:
    return int(
        db.query(func.count(PlanGenerationEvent.id))
        .filter(
            PlanGenerationEvent.job_id == job_id,
            PlanGenerationEvent.event_type.in_(FREE_CLAIM_EVENTS),
        )
        .scalar()
        or 0
    )


# THE BUDGET IS PER EPISODE. A doctor's retry (C5) opens a new generation
# episode, as it does for the C2 call cap: the wall clock starts at the
# latest manual_retry event, else at creation, and only that episode's
# boundary handoffs count. A crash resume, re-claim or requeue stays in its
# episode. These two correlated expressions are the one reading; every reader
# (the handoff UPDATE, the worker, recovery) goes through them.


def _latest_retry(column: str):
    """Correlated: `column` of the job's latest manual_retry event, or NULL."""
    retry = aliased(PlanGenerationEvent)
    return (
        select(func.max(getattr(retry, column)))
        .where(retry.job_id == PlanGenerationJob.id, retry.event_type == MANUAL_RETRY_EVENT)
        .correlate(PlanGenerationJob)
        .scalar_subquery()
    )


def boundary_count_expression():
    """Correlated count of this episode's handoffs, for a fenced mutation's WHERE."""
    return (
        select(func.count(PlanGenerationEvent.id))
        .where(
            PlanGenerationEvent.job_id == PlanGenerationJob.id,
            PlanGenerationEvent.event_type == BOUNDARY_EVENT,
            PlanGenerationEvent.id > func.coalesce(_latest_retry("id"), 0),
        )
        .correlate(PlanGenerationJob)
        .scalar_subquery()
    )


def episode_started_at_expression():
    """Correlated: when the job's current episode began."""
    return func.coalesce(_latest_retry("at"), PlanGenerationJob.created_at)


def _for_job(db, expression, job_id: str):
    return (
        db.query(expression)
        .select_from(PlanGenerationJob)
        .filter(PlanGenerationJob.id == job_id)
        .scalar()
    )


def boundary_count(db, job_id: str) -> int:
    return int(_for_job(db, boundary_count_expression(), job_id) or 0)


def episode_started_at(db, job_id: str) -> datetime | None:
    return _for_job(db, episode_started_at_expression(), job_id)


# THE GENERATION CLOCK COUNTS GENERATION WORK, NOT WAITING AND NOT DEATH.
# The execution guardrail (dispatch_budget.GENERATION_DEADLINE_SECONDS, 360 s; the 240 s SLO is measured) is the
# time the engine spends generating in one episode. Time a job waits in the
# queue for capacity is not generation time: charged to the budget, a job that
# queued 170 s under load would have its first call refused. Time a job lies
# dead between a lost claim and its recovery is not generation time either
# (register RC-3): a crash orphan is detected only after HEARTBEAT_STALE_SECONDS,
# which equals the whole 180 s budget, so a clock running from the first claim
# left every recovered job no budget at all. The release gate measured it: a
# job killed mid-author was resumed 167 s after its first claim with 13 s left,
# and failed EVIDENCE_SOURCE_UNREACHABLE without a search being attempted.
#
# So the budget is the sum of this episode's CLAIM INTERVALS, read from the
# event ledger (the row's started_at is rewritten on every claim):
#   * a claim opens at its `claimed` event;
#   * it closes at a release for shutdown or a budget-boundary handoff (their
#     own time), at an orphan recovery (the dead claim's last heartbeat, which
#     the recovery records; for older rows the latest moment it could have
#     beaten, the recovery time less the staleness window), or at the next
#     claim if nothing closed it;
#   * the open claim is the current one and runs until now.
# A doctor's retry opens a new episode and a new budget.
CLAIM_EVENT = "claimed"
ORPHAN_RECOVERY_EVENTS = ("orphan_readopted", "orphan_recovery_exhausted")
_HANDOFF_EVENTS = (SHUTDOWN_RELEASE_EVENT, BOUNDARY_EVENT)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _claim_end(event_type: str, at: datetime, meta: Any) -> datetime:
    if event_type in ORPHAN_RECOVERY_EVENTS:
        beat = (meta or {}).get("last_heartbeat_at") if isinstance(meta, dict) else None
        if isinstance(beat, str):
            try:
                return _aware(datetime.fromisoformat(beat))
            except ValueError:
                pass
        from app.features.plan_generation.jobs.identity import HEARTBEAT_STALE_SECONDS

        return at - timedelta(seconds=HEARTBEAT_STALE_SECONDS)
    return at


def generation_seconds_spent(db, job_id: str, *, now: datetime | None = None) -> float | None:
    """Seconds of generation work this episode has spent, the current claim
    included, or None when the episode has no claim yet."""
    now = _aware(now) or datetime.now(timezone.utc)
    latest_retry = (
        db.query(func.max(PlanGenerationEvent.id))
        .filter(
            PlanGenerationEvent.job_id == job_id,
            PlanGenerationEvent.event_type == MANUAL_RETRY_EVENT,
        )
        .scalar()
        or 0
    )
    rows = (
        db.query(
            PlanGenerationEvent.event_type, PlanGenerationEvent.at, PlanGenerationEvent.meta
        )
        .filter(
            PlanGenerationEvent.job_id == job_id,
            PlanGenerationEvent.id > latest_retry,
            PlanGenerationEvent.event_type.in_(
                (CLAIM_EVENT, *_HANDOFF_EVENTS, *ORPHAN_RECOVERY_EVENTS)
            ),
        )
        .order_by(PlanGenerationEvent.id)
        .all()
    )
    spent = 0.0
    opened: datetime | None = None
    claimed = False
    for event_type, at, meta in rows:
        at = _aware(at)
        if event_type == CLAIM_EVENT:
            if opened is not None:
                spent += max(0.0, (at - opened).total_seconds())
            opened, claimed = at, True
        elif opened is not None:
            end = min(max(_claim_end(event_type, at, meta), opened), at)
            spent += (end - opened).total_seconds()
            opened = None
    if not claimed:
        return None
    if opened is not None:
        spent += max(0.0, (now - opened).total_seconds())
    return spent


def generation_started_at(db, job_id: str, *, now: datetime | None = None) -> datetime | None:
    """The moment from which the elapsed time equals this episode's generation
    work (generation_seconds_spent), or None before the first claim.

    dispatch_budget.generation_deadline_monotonic reads it as the clock's start.
    """
    now = _aware(now) or datetime.now(timezone.utc)
    spent = generation_seconds_spent(db, job_id, now=now)
    return None if spent is None else now - timedelta(seconds=spent)


def wall_seconds_remaining(started_at: datetime | None, *, now: datetime | None = None) -> float:
    if started_at is None:
        return 0.0
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=timezone.utc)
    return (
        MAX_BOUNDARY_JOB_SECONDS
        - ((now or datetime.now(timezone.utc)) - started_at).total_seconds()
    )


def resumed_after_wait(db, job_id: str) -> bool:
    """Whether the job's latest hand-off was a wait for the AI service, not a
    budget-boundary continuation. A wait starts a fresh attempt (decision D-1),
    so the boundary continuations' wall clock does not bind it."""
    latest = (
        db.query(PlanGenerationEvent.event_type)
        .filter(
            PlanGenerationEvent.job_id == job_id,
            PlanGenerationEvent.event_type.in_((BOUNDARY_EVENT, WAIT_EVENT)),
        )
        .order_by(PlanGenerationEvent.id.desc())
        .first()
    )
    return latest is not None and latest[0] == WAIT_EVENT


def continuation_seconds_remaining(db, job_id: str) -> float | None:
    if not boundary_count(db, job_id) or resumed_after_wait(db, job_id):
        return None
    return wall_seconds_remaining(episode_started_at(db, job_id))
