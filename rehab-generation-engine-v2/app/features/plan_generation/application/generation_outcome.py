"""The job's typed terminal outcome: what the run actually reached, said once.

A doctor draft is persisted `succeeded` - the saved draft the doctor completes,
read by every historical client - so the status alone cannot say whether a plan
was generated. Staging 2026-10-11 (ROOT-LEDGER S2): a quota stop (61560468) was
announced "plan ready", the job list carried no outcome, and the timing read
`objective_met` true for a plan whose four languages were not ready.

THE OUTCOME IS PERSISTED, NOT RE-DERIVED. The success write
(job_repo.mark_succeeded) computes it here from the result it is storing, in the
same fenced UPDATE, into `plan_generation_jobs.outcome` (v1218, which also
backfills historical rows). Every reader - the job read, the job list, the
completion notice, the timing, plan reuse, the host - reads that column and
never the status or the result:

- completed_four_language  a verified plan whose four presentations were all
                           READY when the run ended;
- draft_incomplete         a saved draft that is not that: the case's own
                           clinical or evidence question, a plan with required
                           text the doctor must still write, a plan whose
                           presentations were incomplete, or a stored result
                           this contract cannot read;
- stopped_technical        no verified plan, for a reason in the service
                           (doctor_draft._VERDICT_BY_CAUSE: technical_interruption).

NULL while the job is not settled with a result (queued, running, held for the
clinician, failed, cancelled): the status says those.
"""

from __future__ import annotations

from typing import Any, Mapping

COMPLETED_FOUR_LANGUAGE = "completed_four_language"
DRAFT_INCOMPLETE = "draft_incomplete"
STOPPED_TECHNICAL = "stopped_technical"
TERMINAL_OUTCOMES = (COMPLETED_FOUR_LANGUAGE, DRAFT_INCOMPLETE, STOPPED_TECHNICAL)
# The statuses whose row carries a generation result, hence an outcome.
SETTLED_STATUSES = frozenset({"succeeded", "approving", "approved", "rejected"})


def terminal_outcome(result: Mapping[str, Any] | None) -> str:
    """The outcome of a settled result. Never None: an unreadable result is a
    draft the doctor must complete, never a completed plan."""
    meta = result.get("__meta") if isinstance(result, Mapping) else None
    safety = meta.get("safety") if isinstance(meta, Mapping) else None
    draft = safety.get("doctor_draft") if isinstance(safety, Mapping) else None
    if isinstance(draft, Mapping) and draft.get("cause"):
        from .doctor_draft import is_technical_cause

        # The cause is authoritative even if a historical projection saved an
        # inconsistent outcome. A technical cause never certifies success.
        return STOPPED_TECHNICAL if is_technical_cause(str(draft["cause"])) else DRAFT_INCOMPLETE
    if not _verified_plan(result):
        return DRAFT_INCOMPLETE
    # A required text the doctor must still write (one definition, the one approval
    # refuses blank) is not a completed plan (R-W7-1; staging 3ca82bca).
    from .approval_use_case import _blank_required_leaves
    from .candidate_delivery import is_candidate_result

    # The same predicate approval passes (approval_readiness), so "completed" and
    # "approvable" never read two definitions (Fable audit 11 nit).
    if _blank_required_leaves(dict(result), doctor_completable=is_candidate_result(result)):
        return DRAFT_INCOMPLETE
    # Four languages, as the run left them: the completion evidence the success
    # write stamps into the result (generation_completion.record_generation_completion).
    completion = meta.get("generation_completion") if isinstance(meta, Mapping) else None
    if isinstance(completion, Mapping) and completion.get("state") == "complete":
        return COMPLETED_FOUR_LANGUAGE
    return DRAFT_INCOMPLETE


def generation_outcome(status: str | None, result: Mapping[str, Any] | None) -> str | None:
    """The outcome a settled row must carry; None for any other status.

    For WRITERS (the success write, its event, the worker log) and for tests.
    Readers read the persisted column (`PlanGenerationJob.outcome`)."""
    return terminal_outcome(result) if status in SETTLED_STATUSES else None


def _verified_plan(result: Mapping[str, Any] | None) -> bool:
    # Persistence alone is not evidence that a clinical plan exists.
    if not isinstance(result, Mapping) or result.get("verdict") not in {"proceed", "caution"}:
        return False
    from pydantic import ValidationError
    from ..domain.entities import GeneratedPlan

    try:
        plan = GeneratedPlan.model_validate(dict(result))
    except (ValidationError, TypeError, ValueError):
        return False
    return bool(plan.phases) and not plan.verdict.abstains


# A TECHNICAL STOP IS NEVER PERSISTED AS A BARE SUCCESS (staging job
# bbc6df55, 2026-10-10). The draft keeps `succeeded` for every historical
# reader (the saved draft the doctor completes), and the row names the stop:
# outcome stopped_technical, error_code the draft's typed cause, failure_class
# whether waiting can heal it.
# JOB_LIMIT is NOT transient: doctor_draft.draft_cause gives it only for the
# job's own bounds (GENERATION_DEADLINE_REACHED, PHYSICAL_CALL_CAP_REACHED,
# GENERATION_SPEND_CAP_REACHED), which every other classifier calls final for
# this job - services/generation_episode._CODE_TO_CLASS (validation),
# policy/failure_policy._DRAFT_CODES, jobs/ai_service_wait (never waited out).
# Waiting cannot heal a spent bound (staging 706f/61b8, 84d10aad).
_TRANSIENT_STOP_CAUSES = frozenset(
    {
        "GENERATION_DRAFT_SERVICE_UNAVAILABLE",
        "GENERATION_DRAFT_AI_REQUEST_FAILED",
    }
)


def technical_stop_record(result: Mapping[str, Any] | None) -> tuple[str, str] | None:
    """(error_code, failure_class) for a succeeded row that is a technical stop,
    else None. The code is the draft's typed cause (doctor_draft.DRAFT_CAUSES)."""
    if terminal_outcome(result) != STOPPED_TECHNICAL:
        return None
    meta = (result or {}).get("__meta") or {}
    draft = ((meta.get("safety") or {}) if isinstance(meta, Mapping) else {}).get("doctor_draft") or {}
    cause = str(draft.get("cause") or "GENERATION_DRAFT_SERVICE_FAULT").strip().upper()[:80]
    return cause, ("transient" if cause in _TRANSIENT_STOP_CAUSES else "validation")
