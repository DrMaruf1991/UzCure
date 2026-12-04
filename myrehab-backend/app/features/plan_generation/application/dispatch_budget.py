"""Refuse work at a durable boundary before the enclosing lease can kill it."""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

from app.features.plan_generation.domain.errors import LLMUpstreamError
from app.features.plan_generation.application import call_ledger

FINALIZATION_RESERVE_SECONDS = 15.0

# Every attempt, retry and repair shares this job's durable request budget.
# A new budget requires a new generation ID, never a retry of this job.
# Assessment + author + at most two verification batches + one repair and
# one independent recheck. Retries consume this same durable ceiling.
MAX_PHYSICAL_CALLS_PER_JOB = 6


def physical_calls_available() -> int:
    ctx = call_ledger.current() or {}
    cap = min(
        int(ctx.get("physical_call_cap") or MAX_PHYSICAL_CALLS_PER_JOB), MAX_PHYSICAL_CALLS_PER_JOB
    )
    made = int(ctx.get("prior_physical_calls") or 0) + int(ctx.get("next_index") or 0)
    return max(0, cap - made)


class PhysicalCallCapReached(LLMUpstreamError):
    code = "PHYSICAL_CALL_CAP_REACHED"
    physical_call = False


def _assert_physical_call_cap() -> None:
    # With no ledger open there is no budget to read here, and none is needed:
    # the recording leaf refuses such a request before anything is reserved or
    # sent (UnledgeredDispatchError, audit A7). Only the local fixture, which
    # bills nothing, is dispatched without one.
    ctx = call_ledger.current() or {}
    cap = ctx.get("physical_call_cap")
    if cap is None:
        return
    made = int(ctx.get("prior_physical_calls") or 0) + int(ctx.get("next_index") or 0)
    if made >= int(cap):
        raise PhysicalCallCapReached(
            f"The job has made {made} physical provider requests; the cap is {cap}. "
            "No further request was dispatched."
        )


# ONE CLOCK FOR THE WHOLE GENERATION. The product promise is a plan within 180 s
# of the doctor pressing generate, and every provider call's deadline is what
# remains of that one budget - never a per-stage constant. Staging job b3f751d6
# (build 3408e583) ran assess 11 s, author 35 s, verify 31 s and repair 12 s,
# then issued the recheck with the verifier's own measured deadline (125 s)
# although 91 s of the budget remained; the call aborted at 125 s and the job
# failed PROVIDER_TIMEOUT at 225 s with a verified plan in hand.
GENERATION_DEADLINE_SECONDS = 180.0
# Kept back from every call for the deterministic tail of the run (pruning,
# binding, signing) and the terminal write.
GENERATION_FINALIZATION_RESERVE_SECONDS = 5.0
# Below this no structured answer can come back; the call is not bought.
MIN_PROVIDER_CALL_SECONDS = 10.0


def evidence_time_budget(*, configured: float, batches: int, remaining: float | None) -> float:
    """One source-search window, including queueing and retries, per generation.

    Batch count cannot mint additional time. Keep the minimum dispatch windows
    for author and verifier plus finalization; this is a scheduling boundary,
    never a decision that missing evidence is clinically acceptable.
    """
    import math
    if not math.isfinite(configured) or configured <= 0 or batches < 0:
        raise ValueError('Invalid evidence time budget')
    if remaining is None:
        return configured
    if not math.isfinite(remaining):
        raise ValueError('Invalid remaining generation budget')
    reserve = 2 * MIN_PROVIDER_CALL_SECONDS + GENERATION_FINALIZATION_RESERVE_SECONDS
    return max(0.0, min(configured, remaining - reserve))


class GenerationDeadlineReached(LLMUpstreamError):
    """What remains of the generation deadline cannot fund another provider call."""

    code = "GENERATION_DEADLINE_REACHED"
    physical_call = False


def generation_deadline_monotonic(
    episode_started_at: datetime | None,
    *,
    now: datetime | None = None,
    monotonic_now: float | None = None,
) -> float:
    """The generation deadline on this process's monotonic clock.

    Counted from the episode's first dispatch to a worker
    (recovery_budget.generation_started_at), not from creation and not from
    when this worker picked it up: queue time is capacity, not generation, and
    a resumed attempt spends the same budget. None (no claim recorded) is "now".
    """
    monotonic_now = time.monotonic() if monotonic_now is None else monotonic_now
    if episode_started_at is None:
        return monotonic_now + GENERATION_DEADLINE_SECONDS
    if episode_started_at.tzinfo is None:
        episode_started_at = episode_started_at.replace(tzinfo=timezone.utc)
    elapsed = ((now or datetime.now(timezone.utc)) - episode_started_at).total_seconds()
    return monotonic_now + GENERATION_DEADLINE_SECONDS - max(0.0, elapsed)


def generation_seconds_remaining(deadline: float | None) -> float | None:
    """Seconds a provider call may still use, or None when no deadline is set."""
    if deadline is None:
        return None
    return float(deadline) - time.monotonic() - GENERATION_FINALIZATION_RESERVE_SECONDS


def bind_to_generation_deadline(request: Any, *, additional_seconds: float = 0.0) -> Any:
    """The request with its deadline cut to what remains of the generation.

    Refuses, before anything is dispatched or checkpointed, a call the remaining
    budget cannot fund.
    """
    remaining = generation_seconds_remaining(
        getattr(request, "generation_deadline_monotonic", None)
    )
    if remaining is None:
        return request
    # A retry's backoff is part of the same generation, not free time before
    # buying another full provider window.
    remaining -= additional_seconds
    if remaining < MIN_PROVIDER_CALL_SECONDS:
        raise GenerationDeadlineReached(
            f"{getattr(request, 'generation_stage', None) or 'the call'}: "
            f"{max(0.0, remaining):.0f} s of the {GENERATION_DEADLINE_SECONDS:.0f} s "
            "generation deadline remain; no provider request was dispatched."
        )
    current = getattr(request, "deadline_s", None)
    bound = min(float(current), remaining) if current else remaining
    return replace(request, deadline_s=bound)


class CandidateJobBudgetBoundary(LLMUpstreamError):
    code = "CANDIDATE_JOB_BUDGET_BOUNDARY"
    physical_call = False


def assert_dispatch_budget(request: Any, *, additional_seconds: float = 0.0) -> None:
    _assert_physical_call_cap()
    deadline = getattr(request, "job_deadline_monotonic", None)
    if deadline is None:
        return
    required = (
        float(getattr(request, "deadline_s", None) or 300)
        + FINALIZATION_RESERVE_SECONDS
        + additional_seconds
    )
    if float(deadline) - time.monotonic() < required:
        raise CandidateJobBudgetBoundary(
            "The next complete stage requires a fresh worker lease; no provider request was dispatched."
        )


async def read_within_lease(operation: Any, deadline: float | None) -> Any:
    """Pause cancellable read-only evidence/catalogue work before the watchdog.

    This is never used for a paid LLM dispatch. An interrupted read is not a
    durable empty result and can be repeated under the same episode safely.
    A source's own earlier timeout retains its original classification.
    """
    if deadline is None:
        return await operation()
    remaining = deadline - time.monotonic() - FINALIZATION_RESERVE_SECONDS
    if remaining <= 0:
        raise CandidateJobBudgetBoundary(
            "Read-only source retrieval requires a fresh worker lease."
        )
    timer = asyncio.timeout(remaining)
    try:
        async with timer:
            return await operation()
    except TimeoutError as exc:
        if timer.expired():
            raise CandidateJobBudgetBoundary(
                "Read-only source retrieval paused at the worker lease boundary."
            ) from exc
        raise
