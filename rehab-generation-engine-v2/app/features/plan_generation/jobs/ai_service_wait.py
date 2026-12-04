"""Transient interruptions may wait only within the immutable submission deadline.

Completed call receipts/checkpoints survive waits. Expiry settles the job as
GENERATION_DEADLINE_EXPIRED before resetting unfinished calls; no new claim,
backoff, restart or operator hold renews the submission budget.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

logger = logging.getLogger(__name__)

from app.features.plan_generation.jobs.recovery_budget import WAIT_EVENT  # noqa: E402
WAIT_STEP = "waiting_for_ai_service"
CALL_FLOOR_KEY = "call_floor"

# From a wait's retry_at to the resumed attempt's first dispatch decision, at most:
# the dispatcher sleeps up to worker._IDLE_POLL_SECONDS (5 s) between queue polls.
# Measured on preview 2026-10-07: claims came 0.1-1.9 s after retry_at, and the
# resumed attempt reached its first dispatch 0.03-0.2 s after its claim.
RESUME_LATENCY_SECONDS = 5.0


def stage_fundable_on_resume(stage: str | None, resume_at: datetime, deadline: datetime) -> bool:
    """Whether an attempt resumed at `resume_at` can still dispatch `stage` before
    the submission deadline (dispatch_budget.bind_to_generation_deadline's test)."""
    from app.features.plan_generation.application.dispatch_budget import (
        GENERATION_FINALIZATION_RESERVE_SECONDS,
        MIN_PROVIDER_CALL_SECONDS,
        stage_seconds_available,
    )

    remaining = ((deadline - resume_at).total_seconds() - RESUME_LATENCY_SECONDS
                 - GENERATION_FINALIZATION_RESERVE_SECONDS)
    return stage_seconds_available(stage, remaining) >= MIN_PROVIDER_CALL_SECONDS


def last_useful_resume(deadline: datetime) -> datetime:
    """After this, a resumed attempt can dispatch nothing; it can still deliver
    what it has as a draft (GENERATION_DEADLINE_REACHED), so no wait ends later."""
    from app.features.plan_generation.application.dispatch_budget import (
        GENERATION_FINALIZATION_RESERVE_SECONDS,
        MIN_PROVIDER_CALL_SECONDS,
    )

    return deadline - timedelta(seconds=RESUME_LATENCY_SECONDS + GENERATION_FINALIZATION_RESERVE_SECONDS
                                + MIN_PROVIDER_CALL_SECONDS)

# Backoff between attempts: 15 s doubling to a 300 s ceiling. Unbilled refusals
# (connection, 429, 5xx) cost nothing; the ceiling keeps a long outage to at
# most twelve cheap attempts an hour.
BACKOFF_BASE_SECONDS = 15.0
BACKOFF_CEILING_SECONDS = 300.0
# The operator is alerted (ERROR, alertable) once a job has waited this many
# times in a row: about 13 minutes of outage on the schedule above. The doctor
# is never shown an error; the screen keeps saying the plan will complete.
OPERATOR_ALERT_AFTER_WAITS = 6

# Error codes whose cause is outside the case and outside this code. Exact
# codes as stored on the job row; candidate kinds after "CANDIDATE_TECHNICAL_FAILURE:".
TRANSIENT_CODES = frozenset(
    {
        # c1, c2: the provider refused or failed the request (429, 5xx, connection)
        "PROVIDER_RATE_LIMIT",
        "PROVIDER_5XX",
        "PROVIDER_UNAVAILABLE",
        "LLM_UPSTREAM_ERROR",
        # c3, c4, c5: a call or the attempt ran out of time. Not
        # GENERATION_DEADLINE_REACHED: one immutable clock per submission (v1188),
        # so what a stage may use only shrinks while the job waits; that stop is a
        # bound of this job, delivered as a draft (failure_policy._DRAFT_CODES).
        "PROVIDER_TIMEOUT",
        "LLM_TIMEOUT",
        "JOB_TIMEOUT",
        # c6, c7: a read-only source was unreachable
        "EVIDENCE_SOURCE_UNREACHABLE",
        "REGISTRY_SOURCE_UNREACHABLE",
        # c8: the database was away longer than the in-run wait
        "DATABASE_UNAVAILABLE",
        # c9: the plan was paid for; the next attempt replays it and writes again
        "EVIDENCE_LEDGER_WRITE_FAILED",
        # c10: a degenerate stream is the provider's, not the case's
        "LLM_DEGENERATE_OUTPUT",
        # c11: the attempt's recovery budget, not the job's
        "CANDIDATE_RECOVERY_EXHAUSTED",
        # c12: an uncertain dispatch is waited out, reconciled, then resumed
        "CANDIDATE_DISPATCH_UNRESOLVED",
        # c13, c15: a restart or an unschedulable hand-off
        "PROCESS_RESTART",
        # c14, c16: a worker-lease boundary with no continuation left
        "CANDIDATE_JOB_BUDGET_EXHAUSTED",
        "CANDIDATE_JOB_BUDGET_BOUNDARY",
        # PHYSICAL_CALL_CAP_REACHED is not here: under the three-call contract
        # (owner, 2026-10-09) the cap is the job's whole life; no wait renews it.
        # e9: a deploy changed a prompt, schema or policy while the job ran.
        # The wait carries every completed call forward (OM-5, move_to_waiting)
        # and the next attempt, under the new build, buys only what changed.
        "CONTRACT_CHANGED",
    }
)
CONTRACT_CHANGED = "CONTRACT_CHANGED"
TRANSIENT_CANDIDATE_KINDS = frozenset(
    {
        "LLM_TIMEOUT",
        "PROVIDER_UNAVAILABLE",
        "DEGENERATE_OUTPUT",
        "EVIDENCE_SOURCE_UNREACHABLE",
        "REGISTRY_SOURCE_UNREACHABLE",
        "JOB_BUDGET_BOUNDARY",
        "TECHNICAL_RECOVERY_EXHAUSTED",
        "DISPATCH_UNRESOLVED",
    }
)
# NOT TRANSIENT, AND STILL NEVER FAILED (owner NEVER-FAIL, 2026-10-04). These
# causes do not heal by waiting alone: an operator repairs them (a provider key,
# a provider configuration, the settings, a newer worker build, a defect in this
# code). The job waits `queued` exactly as for a transient cause - the same
# bounded backoff (15 s doubling to 300 s), the same per-attempt bounds (C2
# retry, request cap from the wait's call floor, the attempt clock) and the
# job's durable spend reservation, whose cap ends paid work as a doctor draft
# (NEVER-FAIL d26) - and an operator alert names it.
#
# Configuration causes alert at EVERY wait: nothing but an operator ends them.
OPERATOR_HOLD_CODES = frozenset(
    {
        "PROVIDER_AUTH_FAILURE",  # e5: account, key or permission refused
        "PROVIDER_REQUEST_INVALID",  # e6: no configured provider serves the request
        "PROVIDER_NOT_CONFIGURED",  # e7: no enabled provider at all
        "JOB_VERSION_UNSUPPORTED",  # e10: a newer build's request, left unclaimed
        "JOB_PAYLOAD_UNREADABLE",  # d29: a request this deployment cannot read (key, build)
        # A whole-job AUTHORITY failure that reached the worker boundary (a
        # missing server-owned source-use context, an unreadable generation
        # revision). NOT a source's grant refusal any more: 44e817b mapped
        # every PermissionAuthorityError here, so a refused openFDA lookup was
        # held on the transient backoff like a provider key (staging 05d9d0e9,
        # 2026-10-09) - the assumption that an external source is a whole-job
        # dependency. A grant refusal (SourceUseRefused) is a decision: inside
        # a generation it is an evidence gap (external evidence) or an
        # immediate draft (any other consumer), never a wait
        # (application/evidence_gaps, candidate_pipeline._source_permission_refused).
        "SOURCE_PERMISSION_REQUIRED",
    }
)
# OWNER CONTRACT (2026-10-10): these causes are NOT held. No wait heals an
# unfunded account, a refused key, an invalid model or a job-level permission
# refusal; holding them spent the job's deadline on a backoff loop (staging
# bbc6df55: four waits, ~105 s, then an empty draft persisted `succeeded`).
# The job fails at once with its own code (a distinct terminal outcome the
# doctor can Retry once fixed) and the operator is alerted immediately with a
# stable code naming what to repair. Value: the alert code.
STOP_IMMEDIATELY_ALERTS: dict[str, str] = {
    "PROVIDER_QUOTA_EXHAUSTED": "PROVIDER_CREDIT_EXHAUSTED",
    "PROVIDER_AUTH_FAILURE": "PROVIDER_AUTH_FAILED",
    "PROVIDER_REQUEST_INVALID": "PROVIDER_MODEL_INVALID",
    "PROVIDER_NOT_CONFIGURED": "PROVIDER_NOT_CONFIGURED",
    "SOURCE_PERMISSION_REQUIRED": "SOURCE_PERMISSION_REQUIRED",
}


def stop_alert_code(code: str | None) -> str | None:
    """The operator alert code for a cause that stops immediately, else None."""
    normalized = (code or "").strip().upper()
    family, _, kind = normalized.partition(":")
    if family == "CANDIDATE_TECHNICAL_FAILURE" and kind:
        normalized = kind
    return STOP_IMMEDIATELY_ALERTS.get(normalized)


# Internal causes alert from the OPERATOR_ALERT_AFTER_WAITS-th consecutive wait,
# as a sustained outage does: one occurrence can be a blip.
INTERNAL_HOLD_CODES = frozenset(
    {
        "UNEXPECTED_ERROR",  # d28
        "SETTINGS_UNAVAILABLE",  # e12
    }
)


def operator_alert_threshold(code: str | None) -> int | None:
    """The consecutive wait from which a held job raises an operator alert."""
    normalized = (code or "").strip().upper()
    if normalized in OPERATOR_HOLD_CODES:
        return 1
    if normalized in INTERNAL_HOLD_CODES:
        return OPERATOR_ALERT_AFTER_WAITS
    return None


# A recovery that was exhausted by one of these was exhausted by the request
# itself; repeating it reproduces the failure (truncation at the model's limit,
# a local runtime defect, an oversized context).
_DETERMINISTIC_CAUSES = frozenset(
    {"LLM_TRUNCATED", "LLM_POSTPROCESSING_ERROR", "LLM_RUNTIME_DEPENDENCY_MISSING", "CONTEXT_OVERFLOW"}
)


def is_transient(code: str | None, exc: BaseException | None = None) -> bool:
    """Whether a job ending with `code` waits for the AI service instead of failing."""
    normalized = (code or "").strip().upper()
    family, _, kind = normalized.partition(":")
    if family == "CANDIDATE_TECHNICAL_FAILURE":
        transient = kind in TRANSIENT_CANDIDATE_KINDS
    else:
        transient = normalized in TRANSIENT_CODES
    if transient and exc is not None and _deterministic_cause(exc):
        return False
    return transient


def _deterministic_cause(exc: BaseException) -> bool:
    from app.features.plan_generation.application.candidate_recovery import _local_runtime_failure

    if _local_runtime_failure(exc):
        return True
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and len(seen) < 8 and id(current) not in seen:
        seen.add(id(current))
        if str(getattr(current, "code", "") or "").upper() in _DETERMINISTIC_CAUSES:
            return True
        current = current.__cause__ or current.__context__
    return False


def backoff_seconds(wait_number: int) -> float:
    return min(BACKOFF_CEILING_SECONDS, BACKOFF_BASE_SECONDS * (2 ** max(0, wait_number - 1)))


def _meta(value: Any) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def consecutive_waits(db: Any, job_id: str) -> int:
    """Waits since the job's latest claim that reached a terminal state or the
    doctor's latest retry: how long this outage has lasted, in attempts."""
    from app.features.plan_generation.application.generation_condition import MANUAL_RETRY_EVENT
    from app.models.plan_generation_event import PlanGenerationEvent

    rows = (
        db.query(PlanGenerationEvent.event_type)
        .filter(
            PlanGenerationEvent.job_id == job_id,
            PlanGenerationEvent.event_type.in_((WAIT_EVENT, MANUAL_RETRY_EVENT)),
        )
        .order_by(PlanGenerationEvent.id)
        .all()
    )
    count = 0
    for (event_type,) in rows:
        count = count + 1 if event_type == WAIT_EVENT else 0
    return count


def latest_hold(db: Any, job_id: str) -> dict[str, Any] | None:
    """The hold this job is in: the code and stopped step of its latest wait and
    how many consecutive waits it has had (consecutive_waits' episode: since the
    doctor's latest retry). None for a job that has not waited in this episode.

    Durable, so a new attempt on any worker knows what its submission deadline
    was spent on (doctor_draft.held_cause): codes and step names only, no case text.
    """
    from app.features.plan_generation.application.generation_condition import MANUAL_RETRY_EVENT
    from app.models.plan_generation_event import PlanGenerationEvent

    rows = (
        db.query(PlanGenerationEvent.event_type, PlanGenerationEvent.meta)
        .filter(
            PlanGenerationEvent.job_id == job_id,
            PlanGenerationEvent.event_type.in_((WAIT_EVENT, MANUAL_RETRY_EVENT)),
        )
        .order_by(PlanGenerationEvent.id)
        .all()
    )
    return hold_from_events(rows)


def hold_from_events(rows: Iterable[tuple[str, Any]]) -> dict[str, Any] | None:
    """latest_hold over already-read (event_type, meta) rows in event order."""
    from app.features.plan_generation.application.generation_condition import MANUAL_RETRY_EVENT

    hold: dict[str, Any] | None = None
    for event_type, meta in rows:
        if event_type == MANUAL_RETRY_EVENT:
            hold = None
            continue
        if event_type != WAIT_EVENT:
            continue
        meta = _meta(meta)
        authority = meta.get("authority")
        hold = {
            "code": str(meta.get("code") or "").strip().upper()[:80],
            "stopped_at_step": str(meta.get("stopped_at_step") or "") or None,
            "waits": (hold or {}).get("waits", 0) + 1,
            "retry_at": meta.get("retry_at") if isinstance(meta.get("retry_at"), str) else None,
            # The refused authority's own codes (move_to_waiting), re-validated:
            # one cause model from the refusal to the draft and the screen.
            "authority": _authority_codes(authority) if isinstance(authority, dict) else None,
        }
    return hold


def hold_class(code: str | None) -> str:
    """What waiting can do about a hold: `operator_hold` - only an operator ends
    it (waiting never heals it); `internal` - this service's own fault, alerted
    when sustained; `transient` - expected to heal by waiting."""
    normalized = (code or "").strip().upper()
    if normalized in OPERATOR_HOLD_CODES:
        return "operator_hold"
    if normalized in INTERNAL_HOLD_CODES:
        return "internal"
    return "transient"


def wait_state(rows: Iterable[tuple[str, Any]]) -> dict[str, Any] | None:
    """THE WAIT'S CAUSE, FOR THE READER (job contract `wait`). The step name
    `waiting_for_ai_service` alone told the doctor the AI service was slow while
    the job was in fact held for source permission, which waiting cannot cure
    and which spends the submission deadline (staging 05d9d0e9). Codes only."""
    hold = hold_from_events(rows)
    if hold is None or not hold["code"]:
        return None
    kind = hold_class(hold["code"])
    return {
        "code": hold["code"],
        "hold_class": kind,
        "heals_by_waiting": kind == "transient",
        "waits": hold["waits"],
        "retry_at": hold["retry_at"],
        "authority": hold["authority"],
    }


def latest_wait_floor(db: Any, job_id: str) -> int:
    """The call floor of the job's latest wait: the attempt's requests are above it."""
    from app.models.plan_generation_event import PlanGenerationEvent

    row = (
        db.query(PlanGenerationEvent.meta)
        .filter(PlanGenerationEvent.job_id == job_id, PlanGenerationEvent.event_type == WAIT_EVENT)
        .order_by(PlanGenerationEvent.id.desc())
        .first()
    )
    return int(_meta(row[0]).get(CALL_FLOOR_KEY) or 0) if row is not None else 0


def not_yet_due(db: Any, job_ids: Iterable[str], *, now: datetime | None = None) -> set[str]:
    """Which of `job_ids` are waiting and whose backoff has not elapsed.

    A wait for an uncertain dispatch ends early when that request's receipt lands
    (its holder may finalise it after the reclaim, call_recorder._finalise): the
    answer exists, so the job is due and the next attempt replays it.
    """
    from sqlalchemy import func

    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.plan_generation_event import PlanGenerationEvent

    ids = [str(job_id) for job_id in job_ids]
    if not ids:
        return set()
    now = _aware(now) or datetime.now(timezone.utc)
    latest = (
        db.query(PlanGenerationEvent.job_id, func.max(PlanGenerationEvent.id))
        .filter(PlanGenerationEvent.job_id.in_(ids), PlanGenerationEvent.event_type == WAIT_EVENT)
        .group_by(PlanGenerationEvent.job_id)
        .all()
    )
    if not latest:
        return set()
    metas = (
        db.query(PlanGenerationEvent.job_id, PlanGenerationEvent.at, PlanGenerationEvent.meta)
        .filter(PlanGenerationEvent.id.in_([event_id for _, event_id in latest]))
        .all()
    )
    waiting: dict[str, tuple[datetime | None, int]] = {}
    for job_id, at, meta in metas:
        retry_at = _meta(meta).get("retry_at")
        try:
            due = _aware(datetime.fromisoformat(retry_at)) if isinstance(retry_at, str) else None
        except ValueError:
            due = None
        if due is not None and due > now:
            waiting[str(job_id)] = (_aware(at), int(_meta(meta).get(CALL_FLOOR_KEY) or 0))
    if waiting:
        receipts = (
            db.query(PlanGenerationCall.job_id, PlanGenerationCall.id, PlanGenerationCall.ended_at)
            .filter(
                PlanGenerationCall.job_id.in_(list(waiting)),
                PlanGenerationCall.outcome == "completed",
                PlanGenerationCall.ended_at.is_not(None),
            )
            .all()
        )
        for job_id, call_id, ended_at in receipts:
            began, floor = waiting.get(str(job_id), (None, 0))
            # Reserved before the wait (at or below its floor), answered during it.
            if began is not None and call_id <= floor and _aware(ended_at) > began:
                waiting.pop(str(job_id), None)
    return set(waiting)


def _settle_uncertain_dispatches(db: Any, row: Any, document: dict, now: datetime) -> tuple[dict, datetime | None, int]:
    """c12: an uncertain dispatch is waited out, then resumed.

    While a dispatched request can still be in flight, the job waits until it
    cannot (`in_flight_until`). A late receipt replays on the next attempt
    (CandidateRecoveryProvider reconciles it); a dispatch proven never sent is
    sent once. A request past its window with no receipt is recorded as
    abandoned with its possible cost (unresolved_dispatch.record_abandonment)
    and its entry is cleared, so the next attempt buys that one stage once.
    Returns the document, the moment the job may resume, and how many entries
    were abandoned.
    """
    from app.features.plan_generation.infrastructure.unresolved_dispatch import (
        dispatch_disposition,
        record_abandonment,
        uncertain_entries,
    )

    entries = uncertain_entries(document)
    if not entries:
        return document, None, 0
    from app.features.plan_generation.infrastructure.job_deadline import deadline_for_row

    disposition = dispatch_disposition(db, row)
    if disposition.holds_patient(now):
        until = disposition.in_flight_until
        if disposition.answered or until is None or until.year >= 9999:
            # A receipt is waiting to be replayed, or an unrecorded deadline
            # is bounded by the leaf ceiling on the next pass.
            return document, None, 0
        deadline = deadline_for_row(row)
        if all(stage_fundable_on_resume(call.stage, until, deadline) for call in disposition.possibly_billed):
            return document, until, 0
        # D2: the window ends too late for its stage to be bought again. A request
        # bound to the whole remaining budget always does (author: >= 14 s after
        # the deadline, verify: >= 54 s), so waiting it out only reached expiry.
        # Its claim is displaced (every clinical write is fenced on the claim),
        # the vendor keeps no result (store=false), and its possible cost is
        # recorded below and counted by the spend reservation (OM-3), so it is
        # abandoned now and its stage bought once more while time remains.
    if not disposition.possibly_billed:
        return document, None, 0
    record_abandonment(db, row, disposition, released_by_job_id=str(row.id))
    keep = set(disposition.answered) | set(disposition.never_sent)
    cleared = {key for key, _ in entries if key not in keep}
    stages = {key.split(":")[1] for key in cleared if key.count(":") >= 2}
    kept_entries = {
        key: value
        for key, value in (document.get("entries") or {}).items()
        if key not in cleared and not (key.startswith("retry:") and key.split(":", 1)[1] in stages)
    }
    return {**document, "entries": kept_entries}, None, len(cleared)


# The checkpoint states a resumed attempt dispatches again. "pending" and
# "interrupted" are uncertain dispatches (settled above, never reset here).
_RESETTABLE_STATES = frozenset({"failed", "deferred_at_budget_boundary"})


def reset_unfinished_calls(document: dict) -> tuple[dict, list[dict[str, Any]]]:
    """Every COMPLETED call stays (it is replayed, never bought again); a failed
    or deferred call and its stage's `retry:<stage>` claim go, so the next
    attempt sends it with its own one technical retry (C2).

    Narrower than a doctor's retry (candidate_checkpoint.reset_for_retry) on
    purpose: a transient interruption judged no content, so nothing completed is
    reset, and the registry snapshots stay, because re-reading the catalogue can
    change the author's request and re-buy a completed authoring call.
    """
    entries = dict(document.get("entries") or {})
    reset = [
        key
        for key, value in entries.items()
        if key.startswith("llm:") and isinstance(value, dict) and value.get("state") in _RESETTABLE_STATES
    ]
    stages = {key.split(":")[1] for key in reset}
    reset += [key for key in entries if key.startswith("retry:") and key.split(":", 1)[1] in stages]
    resets = [
        {
            "key": key,
            "attempts": int(entries[key].get("attempts") or 0),
            "error_type": entries[key].get("error_type"),
        }
        for key in reset
        if key.startswith("llm:")
    ]
    for key in reset:
        del entries[key]
    return {**document, "entries": entries}, resets


def _authority_codes(authority: dict) -> dict:
    """Re-validated codes only: a caller cannot put prose on the event."""
    from app.features.plan_generation.infrastructure.source_permission_repo import diagnostic_codes

    return {
        "refused_at": next(iter(diagnostic_codes(authority.get("refused_at") or ())), "unknown"),
        "source": next(iter(diagnostic_codes(authority.get("source") or ())), None),
        "reasons": list(diagnostic_codes(authority.get("reasons") or ())),
    }


def move_to_waiting(
    db: Any,
    *,
    job_id: str,
    code: str,
    from_statuses: tuple[str, ...] = ("running",),
    guard: Iterable[Any] = (),
    now: datetime | None = None,
    authority: dict | None = None,
) -> bool:
    """The job, not terminal: queued again, waiting for the AI service.

    `authority` is a refused source authority's non-secret codes
    (technical_failure.permission_diagnostic); the wait event stores it so the
    job itself says which permission is missing.

    A conditional UPDATE guarded by `from_statuses` and the caller's fence
    predicates, committed with its event; False when the row moved on (another
    owner, a cancel, a terminal state). The checkpoint keeps every completed
    call; a failed or deferred call and its stage's retry claim are reset
    (reset_unfinished_calls), so the next attempt dispatches it fresh with its
    own C2 retry.
    """
    from sqlalchemy import func
    from sqlalchemy.orm import defer

    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.plan_generation_event import PlanGenerationEvent
    from app.models.plan_generation_job import PlanGenerationJob

    now = _aware(now) or datetime.now(timezone.utc)
    row = (
        db.query(PlanGenerationJob)
        # The request is never needed to wait, and a request this deployment
        # cannot decrypt (d29) must still be able to wait.
        .options(defer(PlanGenerationJob.request_payload))
        .filter(PlanGenerationJob.id == job_id, PlanGenerationJob.status.in_(from_statuses), *guard)
        .with_for_update()
        .first()
    )
    if row is None:
        # The row moved on (owner, cancel, terminal). The caller's own pending
        # work in this session is left for the caller to commit.
        return False
    from app.features.plan_generation.infrastructure.job_deadline import expire_due_jobs

    if expire_due_jobs(db, job_id=job_id, statuses=from_statuses, guard=guard, now=now):
        db.commit()
        db.expire(row)
        return True
    previous_status, step = row.status, row.progress_step
    document = row.candidate_checkpoint_json
    resume_after: datetime | None = None
    abandoned = 0
    resets: list[dict[str, Any]] = []
    carried: list[str] | None = None
    if isinstance(document, dict):
        document, resume_after, abandoned = _settle_uncertain_dispatches(db, row, document, now)
        if (code or "").strip().upper() == CONTRACT_CHANGED and resume_after is None:
            # e9: what the doctor's retry did (job_repo.requeue_for_manual_retry),
            # done by the wait itself: completed calls and evidence carried
            # forward under their own request hashes, re-stamped by the next
            # claim. Without it the next attempt meets the same stale identity.
            from app.features.plan_generation.infrastructure.candidate_checkpoint import (
                carry_forward_for_new_contract,
            )

            document, carried = carry_forward_for_new_contract(document)
        document, resets = reset_unfinished_calls(document)
        row.candidate_checkpoint_json = document
    wait_number = consecutive_waits(db, job_id) + 1
    retry_at = now + timedelta(seconds=backoff_seconds(wait_number))
    if resume_after is not None and resume_after > retry_at:
        retry_at = resume_after
    # Never past the last moment a resumed attempt can act: one that cannot
    # dispatch delivers what it has as a draft before the deadline, where a
    # later wait would only end in expiry. (A settled in-flight wait already
    # ends earlier: its stage is fundable after it.)
    from app.features.plan_generation.infrastructure.job_deadline import deadline_for_row

    latest = last_useful_resume(deadline_for_row(row))
    capped = retry_at > latest
    if capped:
        retry_at = max(now, latest)
    floor = (
        db.query(func.max(PlanGenerationCall.id)).filter(PlanGenerationCall.job_id == job_id).scalar()
    )
    row.status = "queued"
    row.progress_step = WAIT_STEP
    row.worker_id = None
    row.heartbeat_at = None
    row.completed_at = None
    row.error_code = None
    row.error_message = None
    row.error_detail = None
    row.failure_class = None
    db.add(
        PlanGenerationEvent(
            job_id=job_id,
            from_state=previous_status,
            to_state="queued",
            event_type=WAIT_EVENT,
            meta={
                "code": (code or "").strip().upper()[:80],
                "wait": wait_number,
                "retry_at": retry_at.isoformat(),
                "stopped_at_step": step,
                CALL_FLOOR_KEY: int(floor or 0),
                "reset_calls": resets,
                "abandoned_dispatches": abandoned,
                **({"retry_at_capped_by_deadline": True} if capped else {}),
                **({"authority": _authority_codes(authority)} if authority else {}),
                **({"checkpoint_carried_forward": CONTRACT_CHANGED, "carried_calls": len(carried)}
                   if carried is not None else {}),
            },
        )
    )
    db.commit()
    log = logger.error if wait_number >= OPERATOR_ALERT_AFTER_WAITS else logger.warning
    log(
        "plan_job_waiting_for_ai_service job_id=%s code=%s wait=%d retry_in_s=%.0f%s",
        job_id,
        code,
        wait_number,
        (retry_at - now).total_seconds(),
        " operator_alert=sustained_outage" if wait_number >= OPERATOR_ALERT_AFTER_WAITS else "",
    )
    return True
