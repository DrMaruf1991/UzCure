"""Refuse work at a durable boundary before the enclosing lease can kill it."""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

from collections import Counter

from app.features.plan_generation.domain.entities import PlanLanguage
from app.features.plan_generation.domain.errors import LLMUpstreamError
from app.features.plan_generation.application import call_ledger

FINALIZATION_RESERVE_SECONDS = 15.0

# EXACTLY THREE PAID CALLS (owner order, 2026-10-09; supersedes X-SM / LM-1's
# five): a rehab plan generation makes one ASSESS, one AUTHOR and one VERIFY
# request, each at most once in the job's whole life. No continuation, no
# second verification batch, no repair or recheck, no per-language translation
# or check, and no retry of any kind: a failed or timed-out call is still the
# stage's one call, and the job ends with its cause. The recording leaf
# enforces this under the job lock before anything is sent
# (call_recorder._assert_three_call_contract); a presentation refresh after a
# doctor's edit is a separate operation with its own quota (refresh_id).
GENERATION_STAGES: tuple[str, ...] = (
    "assess_patient_context",
    "author_grounded_rehabilitation_plan",
    "verify_complete_artifact",
)
MAX_PHYSICAL_CALLS_PER_JOB = len(GENERATION_STAGES)
PRESENTATION_STAGES = frozenset({"translate_plan_presentations", "verify_plan_presentations"})
# PRESENTATION OPERATIONS belong to a doctor's edit, never to a generation
# (owner, 2026-10-09: a generation derives its four presentations from its
# three calls). One edit propagation makes at most ONE translation request for
# every changed sentence and language and ONE independent equivalence check
# (presentation_propagation.py), no repair and no retry. The chunked parallel
# plan of 2026-10-07 (6 chunks x 3 locales x 2 rounds = 36 + 36 requests) existed
# because the English master was translated after it was final, path by path;
# translations keyed by their exact English are now written by the author.
PRESENTATION_MAX_CHUNKS = 1
PRESENTED_LOCALES = len(PlanLanguage) - 1  # every plan language except the English master
PRESENTATION_REPAIR_ROUNDS = 0
PRESENTATION_STAGE_CAPS = {
    "translate_plan_presentations": 1,
    "verify_plan_presentations": 1,
}
MAX_PRESENTATION_CALLS = sum(PRESENTATION_STAGE_CAPS.values())

# No request raises the cap. The SPEC-ORCHESTRATOR gap continuation (a second
# AUTHOR request over externally retrieved evidence) was retired with the
# three-call contract: AUTHOR uses the evidence planned before it, in its one
# call, and an unmet need is withheld and disclosed (candidate_pipeline
# _fill_registry_gaps). Its stage name survives only where persisted rows are
# read (generation_condition.RETIRED_GAP_CONTINUATION_STAGE); the recorder refuses it like any
# stage outside the three.


def physical_call_cap(configured: int | None) -> int:
    """The job's physical cap: the configured cap, never more than the three calls."""
    return min(int(configured or MAX_PHYSICAL_CALLS_PER_JOB), MAX_PHYSICAL_CALLS_PER_JOB)

# The logical-call contract the recording leaf enforces on every reservation
# (call_recorder._insert_pending), as a code property rather than a document:
# a stage may be reserved only after a COMPLETED request of the stage it
# depends on, in the same job. The repair corrects a verdict, so it needs a
# completed verification; the recheck verifies a repair, so it needs one.
LOGICAL_CALL_PREREQUISITE = {
    "translate_plan_presentations": "verify_complete_artifact",
    "verify_plan_presentations": ("translate_plan_presentations", "verify_complete_artifact"),
    "repair_rejected_artifact_paths": "verify_complete_artifact",
    "recheck_repaired_artifact_paths": "repair_rejected_artifact_paths",
}


class LogicalCallContractRefused(LLMUpstreamError):
    """A request outside the logical-call contract; refused before reservation."""

    code = "LOGICAL_CALL_CONTRACT_REFUSED"
    physical_call = False


def physical_calls_available() -> int:
    ctx = call_ledger.current() or {}
    cap = physical_call_cap(ctx.get("physical_call_cap"))
    made = call_ledger.physical_calls_made(ctx) - sum((ctx.get("presentation_counts") or {}).values())
    return max(0, cap - made)


def presentation_calls_available() -> int:
    ctx = call_ledger.current() or {}
    counts = ctx.get("presentation_counts") or {}
    return sum(max(0, cap - counts.get(stage, 0)) for stage, cap in PRESENTATION_STAGE_CAPS.items())


def presentation_operations_available() -> dict[str, int]:
    """Per stage: unused reservations plus completed ones that replay their exact checkpoint."""
    ctx = call_ledger.current() or {}
    counts = ctx.get("presentation_counts") or {}
    completed = Counter(ctx.get("presentation_completed") or ())
    return {stage: max(0, cap - counts.get(stage, 0)) + completed[stage]
            for stage, cap in PRESENTATION_STAGE_CAPS.items()}


class PhysicalCallCapReached(LLMUpstreamError):
    code = "PHYSICAL_CALL_CAP_REACHED"
    physical_call = False


def _assert_physical_call_cap(stage: str = "") -> None:
    # With no ledger open there is no budget to read here, and none is needed:
    # the recording leaf refuses such a request before anything is reserved or
    # sent (UnledgeredDispatchError, audit A7). Only the local fixture, which
    # bills nothing, is dispatched without one.
    ctx = call_ledger.current() or {}
    if ctx.get("refresh_id") and stage not in PRESENTATION_STAGES:
        raise PhysicalCallCapReached("A presentation refresh cannot dispatch a clinical stage.")
    cap = ctx.get("physical_call_cap")
    if cap is None:
        return
    cap = min(int(cap), MAX_PHYSICAL_CALLS_PER_JOB)
    # THE JOB'S stage contract, as the ledger was opened with it (call_ledger.begin
    # `generation_stages`: generation_strategy.stages_for of the job row's strategy);
    # a ledger without one is the production contract. This precheck and the
    # durable leaf (call_recorder._assert_three_call_contract) read one source: the
    # precheck named GENERATION_STAGES by itself and refused the single_llm arm's
    # one request on staging (2026-10-16, 4 of 4 jobs, 0 physical calls).
    allowed = tuple(ctx.get("generation_stages") or GENERATION_STAGES)
    if not ctx.get("refresh_id") and stage not in allowed:
        # A request that names no stage used to pass this check (`if stage and ...`)
        # and was only counted against the total cap. Every generation request must
        # name one of this job's calls, so the contract cannot be bypassed silently.
        raise LogicalCallContractRefused(
            f"{stage or 'a request naming no stage'} is not one of this generation's "
            f"{len(allowed)} calls; no request was dispatched.")
    if stage in PRESENTATION_STAGES and not call_ledger.is_evaluation(ctx):
        if (ctx.get("presentation_counts") or {}).get(stage, 0) >= PRESENTATION_STAGE_CAPS[stage]:
            raise PhysicalCallCapReached("The presentation operations are fully reserved; no further request was dispatched.")
        return  # Durable recorder enforces the dedicated quota under the job lock.
    made = call_ledger.physical_calls_made(ctx) - sum((ctx.get("presentation_counts") or {}).values())
    if made >= int(cap):
        raise PhysicalCallCapReached(
            f"The job has made {made} physical provider requests; the cap is {cap}. "
            "No further request was dispatched."
        )


# ONE IMMUTABLE CLOCK FOR THE ACCEPTED SUBMISSION. Admission captures and
# persists the absolute deadline before snapshot preparation; queueing, waits,
# recovery and every provider call share it. Workers use
# submission_deadline_monotonic(), never a new per-claim deadline. The older
# per-attempt clock below remains a compatibility helper, not this lifecycle.
# Stage reserves divide what remains; summing independent stage constants or
# restarting a claim cannot extend the accepted job's budget.
#
# THE TARGET IS NOT THE KILL (staging 84d10aad, 2026-10-13). The owner's 240 s
# is a TARGET ("Target <= 240 s per plan"; directive: "do not sacrifice clinical
# correctness to meet the deadline"): it is measured and reported on every job
# (generation_timing: slo_objective_seconds, four_language_slo_met,
# slo_exceeded). It used to be this execution clock too, so a four-language plan
# that needed 250-290 s was KILLED mid-author and the doctor got no plan:
# measured live, EN 706f author cut at 133.0 s, uz-Cyrl 61b8 at 137.0 s, RU 47e0
# verify cut at 40.0 s after a complete 144.4 s author. The execution ceiling is
# the bound on runaway paid work; the target stays 240 s and every miss is
# reported, never hidden.
GENERATION_SLO_SECONDS = 240.0
GENERATION_DEADLINE_SECONDS = 360.0
GENERATION_DEADLINE_ENV = "PLAN_V2_GENERATION_DEADLINE_SECONDS"
# Legacy watchdog/shutdown-drain allowance for receipt cleanup. It does not
# extend the persisted admission deadline or permit a late successful commit.
GENERATION_FINALIZATION_TAIL_SECONDS = 20.0
# Kept back from every call for the deterministic tail of the run (pruning,
# binding, signing) and the terminal write.
GENERATION_FINALIZATION_RESERVE_SECONDS = 5.0
# Below this no structured answer can come back; the call is not bought.
MIN_PROVIDER_CALL_SECONDS = 10.0

# WHAT EACH LATER MANDATORY STAGE IS GUARANTEED while an earlier one runs, in
# seconds: the slowest call of that stage on record, with margin. A scheduling
# figure, not a clinical one: a stage that would leave a later mandatory stage
# less than its reserve is cut (or refused) instead, so an attempt never spends
# its last seconds on a call whose successors cannot finish.
#
# RE-MEASURED 2026-10-13 (tests/fixtures/stage_latency_staging_20261013.json,
# guarded by test_stage_reserves_cover_measured_latency). The former 90/40 s
# came from the 2026-10-04 single-language corpus (author max 80.3 s, verify
# 36.3 s) and were never re-measured when AUTHOR began writing four languages
# (1cb78423, d584f991): four-language author runs 110.3-144.4 s complete and
# >137.0 s cut; verify 39.7 s complete and >40.0 s cut.
# RE-MEASURED 2026-10-17 (tests/fixtures/stage_latency_staging_20261017.json): the
# author's effort is now bounded by its deadline (candidate_budget.effort_within_
# deadline) and the two completed four-language author calls at effort low ran
# 124.0 s and 140.4 s; the slowest author call on record stays 144.4 s
# (2026-10-13). 150 s stays above it, and what it releases funds the assessment
# at effort medium (93 s measured, 15 -> 53 facts, 6 of 9 -> 9 of 9 medicines):
# a fresh 360 s attempt gives ASSESS 120 s, the bound's 1.25 x 93 s.
AUTHOR_RESERVE_SECONDS = 150.0
VERIFY_RESERVE_SECONDS = 75.0
EVIDENCE_RESERVE_SECONDS = 10.0
STAGE_RESERVE_SECONDS: dict[str, float] = {
    "assess_patient_context": EVIDENCE_RESERVE_SECONDS + AUTHOR_RESERVE_SECONDS + VERIFY_RESERVE_SECONDS,
    "evidence_retrieval": AUTHOR_RESERVE_SECONDS + VERIFY_RESERVE_SECONDS,
    "author_grounded_rehabilitation_plan": VERIFY_RESERVE_SECONDS,
    # The internal registry refinement of an unmet need runs after AUTHOR
    # (pipeline/registry_refinement); only VERIFY follows it. It used to keep a
    # further 30 s for the retired gap continuation, a call nothing makes.
    "gap_evidence_retrieval": VERIFY_RESERVE_SECONDS,
    # The experiment's one generative request (generation_strategy.SINGLE_REQUEST_STAGE)
    # reserves only the shared verification that follows it.
    "author_complete_plan_single_request": VERIFY_RESERVE_SECONDS,
}
# THE SMALLEST DEADLINE THAT CAN FUND WHAT IT PROMISES, derived, never a literal:
# ASSESS's minimum real call plus every later stage's reserve plus the
# finalization reserve. The former literal 60 s was below even the old reserves
# (155 s): a deadline inside the accepted range booted cleanly and then refused
# EVERY generation at ASSESS (GENERATION_DEADLINE_REACHED).
GENERATION_DEADLINE_MIN_SECONDS = (
    STAGE_RESERVE_SECONDS["assess_patient_context"] + MIN_PROVIDER_CALL_SECONDS
    + GENERATION_FINALIZATION_RESERVE_SECONDS
)
# The bounded repair keeps half of what remains for its independent recheck:
# a repaired value nothing can verify is withheld anyway.
REPAIR_STAGE = "repair_rejected_artifact_paths"


def generation_deadline_seconds() -> float:
    """The configured admission budget (PLAN_V2_GENERATION_DEADLINE_SECONDS).

    Read per call, so a test or an incident can change it without a restart;
    PlanV2Settings validates the same variable at boot. A value outside
    [GENERATION_DEADLINE_MIN_SECONDS, 360] is refused, never clamped: a misconfigured clock is an error.
    This is the execution ceiling; the owner's 240 s target is
    GENERATION_SLO_SECONDS, measured by generation_timing.
    """
    import math
    import os

    raw = (os.environ.get(GENERATION_DEADLINE_ENV) or "").strip()
    if not raw:
        return GENERATION_DEADLINE_SECONDS
    value = float(raw)
    if not math.isfinite(value) or not (
        GENERATION_DEADLINE_MIN_SECONDS <= value <= GENERATION_DEADLINE_SECONDS
    ):
        raise ValueError(
            f"{GENERATION_DEADLINE_ENV}={raw!r} is outside "
            f"[{GENERATION_DEADLINE_MIN_SECONDS:.0f}, {GENERATION_DEADLINE_SECONDS:.0f}] s"
        )
    return value


def routed_leaf_ceiling_seconds() -> float:
    """The longest ONE provider request may run: the configured admission budget.

    Every request is already cut to what remains of the shared deadline, so the leaf
    ceiling (LLM_TIMEOUT_OPENAI) is derived from the same clock instead of being
    a second number; an explicit setting may only lower it.
    """
    ceiling = generation_deadline_seconds()
    try:
        from app.core.config import get_settings

        configured = getattr(get_settings(), "LLM_TIMEOUT_OPENAI", None)
    except Exception:  # noqa: BLE001 - the derived ceiling still bounds the call
        configured = None
    if isinstance(configured, (int, float)) and not isinstance(configured, bool) and configured > 0:
        return float(min(float(configured), ceiling))
    return ceiling


def stage_reserve_seconds(stage: str | None, remaining: float) -> float:
    """What the mandatory stages after `stage` keep of `remaining` seconds."""
    if stage == REPAIR_STAGE:
        return max(0.0, remaining) / 2
    return STAGE_RESERVE_SECONDS.get(str(stage or ""), 0.0)


def stage_seconds_available(stage: str | None, remaining: float) -> float:
    """The most a call of `stage` may use when `remaining` seconds are left."""
    return remaining - stage_reserve_seconds(stage, remaining)


def evidence_time_budget(*, configured: float, batches: int, remaining: float | None) -> float:
    """One source-search window, including queueing and retries, per attempt.

    Batch count cannot mint additional time. The author's and the verifier's
    reserves stay out of reach (STAGE_RESERVE_SECONDS["evidence_retrieval"]);
    this is a scheduling boundary, never a decision that missing evidence is
    clinically acceptable.
    """
    import math
    if not math.isfinite(configured) or configured <= 0 or batches < 0:
        raise ValueError('Invalid evidence time budget')
    if remaining is None:
        return configured
    if not math.isfinite(remaining):
        raise ValueError('Invalid remaining generation budget')
    return max(0.0, min(configured, stage_seconds_available("evidence_retrieval", remaining)))


class GenerationDeadlineReached(LLMUpstreamError):
    """What remains of the shared deadline cannot fund the next provider call."""

    code = "GENERATION_DEADLINE_REACHED"
    physical_call = False


def monotonic() -> float:
    """The one clock every deadline reads (a seam a virtual-clock test replaces)."""
    return time.monotonic()


def wall_clock() -> datetime:
    """The UTC instant the persisted submission deadline is read against.

    The seam beside `monotonic`: a virtual-clock test advances both, or a new
    attempt maps the immutable deadline onto a clock that never moved and gets a
    fresh budget production never gives it.
    """
    return datetime.now(timezone.utc)


def generation_deadline_monotonic(
    attempt_started_at: datetime | None,
    *,
    now: datetime | None = None,
    monotonic_now: float | None = None,
) -> float:
    """Legacy relative-clock helper retained for direct callers and fixtures.

    Production durable jobs use submission_deadline_monotonic() with the
    persisted admission deadline. Calling this helper with a new claim start
    must never replace that deadline or forgive queue/recovery time.
    """
    monotonic_now = monotonic() if monotonic_now is None else monotonic_now
    budget = generation_deadline_seconds()
    if attempt_started_at is None:
        return monotonic_now + budget
    if attempt_started_at.tzinfo is None:
        attempt_started_at = attempt_started_at.replace(tzinfo=timezone.utc)
    elapsed = ((now or datetime.now(timezone.utc)) - attempt_started_at).total_seconds()
    return monotonic_now + budget - max(0.0, elapsed)


def submission_deadline_monotonic(
    deadline_at: datetime, *, now: datetime | None = None,
    monotonic_now: float | None = None,
) -> float:
    """Map the immutable durable UTC deadline onto this process's clock.

    Negative remaining time stays negative: a restart never renews the budget.
    """
    if deadline_at.tzinfo is None:
        raise ValueError("Submission deadline must have a timezone")
    current = now or wall_clock()
    clock = monotonic() if monotonic_now is None else monotonic_now
    return clock + (deadline_at - current).total_seconds()


def generation_seconds_remaining(deadline: float | None) -> float | None:
    """Seconds a provider call may still use, or None when no deadline is set."""
    if deadline is None:
        return None
    return float(deadline) - monotonic() - GENERATION_FINALIZATION_RESERVE_SECONDS


def slo_seconds_remaining(deadline: float | None) -> float | None:
    """Seconds left before the owner's 240 s SLO, from the same persisted deadline.

    The persisted deadline is the execution GUARDRAIL (admission + ceiling); the
    SLO falls the guardrail's headroom earlier. Decisions that trade speed for
    cost (service_tier_policy) read THIS clock: on the guardrail they saw 150+ s
    of slack while the SLO had 30 s, and chose the half-speed tier (Fable W3-10).
    """
    remaining = generation_seconds_remaining(deadline)
    if remaining is None:
        return None
    ceiling = generation_deadline_seconds()
    return remaining - (ceiling - min(GENERATION_SLO_SECONDS, ceiling))


def attempt_watchdog_seconds(deadline: float) -> float:
    """Legacy watchdog allowance, including receipt-cleanup time.

    This helper does not authorize a late success or extend a durable job.
    """
    return max(0.0, float(deadline) - monotonic()) + GENERATION_FINALIZATION_TAIL_SECONDS


def bind_to_generation_deadline(request: Any, *, additional_seconds: float = 0.0) -> Any:
    """The request with its deadline cut to what remains of the submission, less
    what the mandatory stages after its own are guaranteed.

    Refuses, before anything is dispatched or checkpointed, a call the remaining
    budget cannot fund. Every dispatch path binds here: the pipeline's call,
    the technical retry (candidate_recovery) and the rate-limit wait
    (rate_limit_retry_provider).
    """
    remaining = generation_seconds_remaining(
        getattr(request, "generation_deadline_monotonic", None)
    )
    if remaining is None:
        return request
    # A retry's backoff is part of the same submission, not free time before
    # buying another full provider window.
    remaining -= additional_seconds
    stage = getattr(request, "generation_stage", None)
    available = stage_seconds_available(stage, remaining)
    if available < MIN_PROVIDER_CALL_SECONDS:
        raise GenerationDeadlineReached(
            f"{stage or 'the call'}: {max(0.0, available):.0f} s of the "
            f"{generation_deadline_seconds():.0f} s attempt deadline remain for this stage; "
            "no provider request was dispatched."
        )
    current = getattr(request, "deadline_s", None)
    bound = min(float(current), available) if current else available
    return replace(request, deadline_s=bound)


class CandidateJobBudgetBoundary(LLMUpstreamError):
    code = "CANDIDATE_JOB_BUDGET_BOUNDARY"
    physical_call = False


def assert_dispatch_budget(request: Any, *, additional_seconds: float = 0.0) -> None:
    _assert_physical_call_cap(str(getattr(request, "generation_stage", "") or ""))
    deadline = getattr(request, "job_deadline_monotonic", None)
    if deadline is None:
        return
    # The worker now shares the submission deadline with the provider. A
    # duplicate lease reserve would reject a correctly clipped verifier after
    # even a small checkpoint write. The provider window already excludes the
    # generation finalization reserve, and the outer watchdog bounds the job.
    # Requests without that shared clock retain their legacy lease reserve.
    shared = getattr(request, "generation_deadline_monotonic", None)
    reserve = (0.0
               if shared is not None and float(deadline) <= float(shared)
               else FINALIZATION_RESERVE_SECONDS)
    required = float(getattr(request, "deadline_s", None) or 300) + reserve + additional_seconds
    if float(deadline) - monotonic() < required:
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
    remaining = deadline - monotonic() - FINALIZATION_RESERVE_SECONDS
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
