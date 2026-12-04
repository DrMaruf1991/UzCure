"""Separate durable cooperative continuations from interrupted worker claims."""

from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from app.features.plan_generation.application.generation_condition import MANUAL_RETRY_EVENT
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob

MAX_BOUNDARY_CONTINUATIONS = 8
MAX_BOUNDARY_JOB_SECONDS = 2700
BOUNDARY_EVENT = "continued_at_budget_boundary"
SHUTDOWN_RELEASE_EVENT = "released_for_shutdown"
# Claims that were not the job's fault: a cooperative handoff, a clean release
# at shutdown, a doctor's retry. None of them counts against the stale-claim
# budget; three routine deploys used to fail a good job (review F7).
FREE_CLAIM_EVENTS = (BOUNDARY_EVENT, SHUTDOWN_RELEASE_EVENT, MANUAL_RETRY_EVENT)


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


# THE GENERATION CLOCK STARTS AT THE EPISODE'S FIRST DISPATCH, NOT AT CREATION.
# The 180 s product budget (dispatch_budget.GENERATION_DEADLINE_SECONDS) is the
# time the engine spends generating. Time a job waits in the queue for capacity
# is not generation time: charged to the budget, a job that queued 170 s under
# load would have its first call refused and fail without ever running, the
# opposite of generating broadly. The clock is the episode's FIRST
# queued->running claim - read from the event ledger, because the job row's
# started_at is rewritten on every claim and a resumed attempt would otherwise
# restart the clock. A doctor's retry opens a new episode and a new clock.
def generation_started_at_expression():
    """Correlated: when this episode was first dispatched to a worker, or NULL."""
    claim = aliased(PlanGenerationEvent)
    return (
        select(func.min(claim.at))
        .where(
            claim.job_id == PlanGenerationJob.id,
            claim.to_state == "running",
            claim.at >= episode_started_at_expression(),
        )
        .correlate(PlanGenerationJob)
        .scalar_subquery()
    )


def generation_started_at(db, job_id: str) -> datetime | None:
    return _for_job(db, generation_started_at_expression(), job_id)


def wall_seconds_remaining(started_at: datetime | None, *, now: datetime | None = None) -> float:
    if started_at is None:
        return 0.0
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=timezone.utc)
    return (
        MAX_BOUNDARY_JOB_SECONDS
        - ((now or datetime.now(timezone.utc)) - started_at).total_seconds()
    )


def continuation_seconds_remaining(db, job_id: str) -> float | None:
    if not boundary_count(db, job_id):
        return None
    return wall_seconds_remaining(episode_started_at(db, job_id))
