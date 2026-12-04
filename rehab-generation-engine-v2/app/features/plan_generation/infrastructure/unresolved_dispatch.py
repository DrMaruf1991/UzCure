"""Provider uncertainty is an unresolved patient intent, not reusable capacity.

A call that may have reached the vendor is never sent again by replaying its
job's checkpoint: that job stays refused. This module decides for how long the
uncertainty also holds the PATIENT, from durable facts alone.

The checkpoint marks a dispatch `pending` before the recording leaf reserves
its physical call, and the reservation (call_recorder._insert_pending) commits
under the claim's exclusive job lock before the request leaves the process. So
each `pending`/`interrupted` entry of a generation that can no longer dispatch
(terminal, or re-claimed) is exactly one of:

  never sent       no reservation row for that dispatch. No row, no request
                   ("No row, no dispatch", call_recorder), and the fenced
                   reservation cannot happen any more. Not uncertain at all:
                   it holds nobody and the job's own Retry may dispatch it.
  answered         a completed, schema-valid receipt exists. The job's Retry
                   replays it; until then, or until an operator settles it, it
                   holds the patient (unchanged).
  possibly billed  reserved, with no usable answer: `pending` after a lost
                   process, `cancelled`, `timeout`. The vendor may have billed
                   it and its answer is lost. It holds the patient only while
                   the request can still be in flight: its row's start plus the
                   deadline it carried (or the longest configured provider
                   ceiling when it carried none) plus a grace. After that it is
                   ABANDONED, possibly billed: recorded on the dead job when the
                   patient's next intent is admitted, never replayed.

A reserved row that never recorded its outcome is possibly billed whatever its
checkpoint entry says, so a lost finalisation cannot hide one.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import exists, func

from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob

UNRESOLVED_CODES = (
    "CANDIDATE_DISPATCH_UNRESOLVED",
    "CANDIDATE_TECHNICAL_FAILURE:DISPATCH_UNRESOLVED",
)
TERMINAL_STATUSES = ("failed", "cancelled")
UNCERTAIN_STATES = frozenset({"pending", "interrupted"})

# Written on every pending checkpoint record (SqlCandidateCheckpoint.write):
#   episode_floor   the call floor of the manual-retry episode that dispatched it;
#   dispatch_floor  the job's highest call id when `pending` was written, read
#                   under the job lock every reservation also takes, so this
#                   dispatch's own rows are exactly those above it;
#   dispatch_claim  the claim (attempt_count) that wrote it.
EPISODE_FLOOR_KEY = "episode_floor"
DISPATCH_FLOOR_KEY = "dispatch_floor"
DISPATCH_CLAIM_KEY = "dispatch_claim"

# A provider leaf enforces a call's deadline in-process, from just after its
# reservation committed. The margin covers the reservation transaction and the
# adapter's preparation before its clock starts, the int() truncation of the
# recorded deadline, and clock skew between this process and the database.
IN_FLIGHT_GRACE_SECONDS = 60

# On the dead job, when the patient's next intent is admitted past the deadline.
ABANDONED_EVENT = "dispatch_abandoned"
NEVER_SENT_ERROR = "DispatchNeverSent"

# A received answer: the request is over and its usage is on the row.
_ANSWERED = frozenset({"completed"})


def unresolved_job_predicate():
    # Pending physical work is independent evidence when a generic worker
    # failure obscured its original disposition. No clinical taxonomy here.
    pending = exists().where(
        PlanGenerationCall.job_id == PlanGenerationJob.id,
        PlanGenerationCall.outcome == "pending",
    )
    return PlanGenerationJob.status.in_(TERMINAL_STATUSES) & (
        func.upper(PlanGenerationJob.error_code).in_(UNRESOLVED_CODES) | pending
    )


def uncertain_entries(document) -> list[tuple[str, dict]]:
    entries = document.get("entries") if isinstance(document, dict) else None
    if not isinstance(entries, dict):
        return []
    return [
        (key, value)
        for key, value in entries.items()
        if isinstance(key, str) and key.startswith("llm:") and isinstance(value, dict)
        and value.get("state") in UNCERTAIN_STATES
    ]


def has_uncertain_checkpoint(document):
    return bool(uncertain_entries(document))


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def unrecorded_deadline_seconds() -> float:
    """The longest a request the engine dispatched can be in flight, when its row
    recorded no deadline.

    The routed leaf (openai_provider) runs every request under min(request
    deadline, its ceiling), and that ceiling is the attempt deadline itself
    (dispatch_budget.routed_leaf_ceiling_seconds, decision D-1), so no request
    outlives it. Only the routed leaf counts (V2-C85): the Gemini and Claude
    ceilings belong to adapters the engine no longer has; taking their maximum
    held a patient for 1080 s after a run ended.
    """
    from app.features.plan_generation.application.dispatch_budget import (
        routed_leaf_ceiling_seconds,
    )

    return float(routed_leaf_ceiling_seconds())


def in_flight_until(started_at: datetime | None, deadline_s: int | None) -> datetime | None:
    """The latest moment the physical request reserved at `started_at` can be in flight.

    None only for a row with no start, which the schema forbids.
    """
    start = _aware(started_at)
    if start is None:
        return None
    seconds = (int(deadline_s) + 1) if deadline_s and int(deadline_s) > 0 else unrecorded_deadline_seconds()
    return start + timedelta(seconds=seconds + IN_FLIGHT_GRACE_SECONDS)


def dispatch_rows(calls, record: dict) -> list:
    """The physical rows of one checkpointed dispatch: its stage and prompt, reserved
    after its pending record. A record without either floor predates them and is
    matched against the whole job, which can only find more rows, never fewer."""
    stage, sha = record.get("stage"), record.get("prompt_sha")
    lower = record.get(DISPATCH_FLOOR_KEY)
    if type(lower) is not int:
        lower = record.get(EPISODE_FLOOR_KEY)
    if type(lower) is not int:
        lower = None
    return [
        c for c in calls
        if c.stage == stage and c.prompt_sha == sha and (lower is None or c.id > lower)
    ]


@dataclass(frozen=True)
class PhysicalCall:
    id: int
    stage: str | None
    outcome: str
    started_at: datetime | None
    deadline_s: int | None
    in_flight_until: datetime | None


@dataclass(frozen=True)
class DispatchDisposition:
    """What a terminal job's uncertain provider work can still become."""

    uncertain: int
    answered: tuple[str, ...]
    never_sent: tuple[str, ...]
    possibly_billed: tuple[PhysicalCall, ...]

    @property
    def in_flight_until(self) -> datetime | None:
        moments = [c.in_flight_until for c in self.possibly_billed]
        if any(moment is None for moment in moments):
            return datetime.max.replace(tzinfo=timezone.utc)
        return max(moments, default=None)

    def holds_patient(self, now: datetime) -> bool:
        until = self.in_flight_until
        return bool(self.answered) or (until is not None and now < until)

    def abandoned(self, now: datetime) -> bool:
        return bool(self.possibly_billed) and not self.holds_patient(now)

    def not_dispatched(self) -> bool:
        return bool(self.never_sent) and not self.answered and not self.possibly_billed


def dispatch_disposition(db, job) -> DispatchDisposition:
    """Classify a terminal job's uncertain provider work from its durable rows.

    Only meaningful once nothing can reserve for this job any more: a terminal
    status, or a later claim (call_recorder's fenced reservation)."""
    from app.features.plan_generation.application.generation_condition import (
        episode_call_floors,
    )
    from .candidate_checkpoint import completed_receipt

    calls = (
        db.query(
            PlanGenerationCall.id,
            PlanGenerationCall.stage,
            PlanGenerationCall.prompt_sha,
            PlanGenerationCall.outcome,
            PlanGenerationCall.started_at,
            PlanGenerationCall.deadline_s,
            # What call_ledger.possibly_sent reads, below.
            PlanGenerationCall.attempt_no,
            PlanGenerationCall.reservation_token,
            PlanGenerationCall.provider_observation_json,
        )
        .filter(PlanGenerationCall.job_id == job.id)
        .order_by(PlanGenerationCall.id)
        .all()
    )
    entries = uncertain_entries(getattr(job, "candidate_checkpoint_json", None))
    answered: list[str] = []
    never_sent: list[str] = []
    billed: set[int] = set()
    current_floor: list[int] = []

    def floor() -> int:
        if not current_floor:
            current_floor.append((episode_call_floors(db, job.id) or [0])[-1])
        return current_floor[0]

    for key, record in entries:
        stage, sha = record.get("stage"), record.get("prompt_sha")
        if not isinstance(stage, str) or not sha or not key.startswith("llm:" + stage + ":"):
            # Its dispatch cannot be named: every unanswered row may be it.
            billed.update(c.id for c in calls if c.outcome not in _ANSWERED)
            continue
        if isinstance(record.get("schema"), dict) and completed_receipt(
            db, job.id, record, current_floor=floor
        ) is not None:
            answered.append(key)
            continue
        rows = dispatch_rows(calls, record)
        if not rows:
            never_sent.append(key)
            continue
        billed.update(c.id for c in rows)
    # A pending row is possibly billed unless the one predicate proves it never
    # sent (call_ledger.possibly_sent; the job's current attempt decides).
    from app.features.plan_generation.application.call_ledger import possibly_sent

    attempt = getattr(job, "attempt_count", None)
    billed.update(c.id for c in calls if c.outcome == "pending" and possibly_sent(c, attempt))
    code = (getattr(job, "error_code", None) or "").strip().upper()
    if not entries and code in UNRESOLVED_CODES:
        # The code names an uncertain dispatch the checkpoint no longer shows.
        billed.update(c.id for c in calls if c.outcome not in _ANSWERED)
    return DispatchDisposition(
        uncertain=len(entries),
        answered=tuple(answered),
        never_sent=tuple(never_sent),
        possibly_billed=tuple(
            PhysicalCall(
                id=int(c.id),
                stage=c.stage,
                outcome=str(c.outcome),
                started_at=_aware(c.started_at),
                deadline_s=c.deadline_s,
                in_flight_until=in_flight_until(c.started_at, c.deadline_s),
            )
            for c in calls
            if c.id in billed
        ),
    )


class HeldPatient(tuple):
    """(job_id, status, doctor_id) of the generation that holds the patient, as
    before, plus `in_flight_until`: when its provider work can no longer be in
    flight, or None when a confirmed answer awaiting its Retry holds it."""

    in_flight_until: datetime | None = None

    def __new__(cls, job_id, status, doctor_id, in_flight_until=None):
        held = super().__new__(cls, (job_id, status, doctor_id))
        held.in_flight_until = in_flight_until
        return held


def _now(now: datetime | None) -> datetime:
    return _aware(now) or datetime.now(timezone.utc)


def _uncertain_terminal_jobs(db, scope):
    """Scoped terminal jobs that may carry uncertain provider work, each once."""
    checked = set()
    candidates = db.query(PlanGenerationJob).filter(*scope, unresolved_job_predicate()).yield_per(32)
    for row in candidates:
        checked.add(row.id)
        yield row
    # A process can disappear after writing pending but before reserving a call.
    # The checkpoint is encrypted, so inspect scoped failed/cancelled history in
    # bounded batches; its disposition then reads the physical rows.
    history = db.query(PlanGenerationJob).filter(
        *scope, PlanGenerationJob.status.in_(TERMINAL_STATUSES),
        PlanGenerationJob.candidate_checkpoint_json.is_not(None),
    ).yield_per(32)
    for row in history:
        if row.id not in checked and has_uncertain_checkpoint(row.candidate_checkpoint_json):
            yield row


def _scan(db, scope, now):
    """(the first job that still holds the scope, the jobs it may abandon)."""
    from .historical_settlement import is_historically_settled

    abandoned = []
    for row in _uncertain_terminal_jobs(db, scope):
        disposition = dispatch_disposition(db, row)
        if not disposition.holds_patient(now) and not disposition.abandoned(now):
            continue
        if is_historically_settled(db, row):
            continue
        if disposition.holds_patient(now):
            until = None if disposition.answered else disposition.in_flight_until
            return HeldPatient(row.id, row.status, row.doctor_id, until), []
        abandoned.append((row, disposition))
    return None, abandoned


def unresolved_patient_job(db, *, patient_id, clinic_id, now: datetime | None = None):
    """The patient's terminal generation that still holds the patient, or None."""
    scope = (PlanGenerationJob.patient_id == patient_id, PlanGenerationJob.clinic_id == clinic_id)
    return _scan(db, scope, _now(now))[0]


def unresolved_request_job(db, *, doctor_id, clinic_id, request_hash, now: datetime | None = None):
    """The same request's terminal generation that still holds it (no patient scope)."""
    scope = (
        PlanGenerationJob.doctor_id == doctor_id,
        PlanGenerationJob.clinic_id == clinic_id,
        PlanGenerationJob.request_hash == request_hash,
    )
    return _scan(db, scope, _now(now))[0]


def release_patient_for_new_intent(
    db, *, patient_id, clinic_id, released_by_job_id: str, now: datetime | None = None
) -> HeldPatient | None:
    """Admit a new intent for the patient, or name the generation that holds it.

    Caller holds the patient's episode lock. Abandoned uncertainty is recorded
    on its dead job inside the caller's transaction, so the record commits
    with the admission it explains, or not at all.
    """
    scope = (PlanGenerationJob.patient_id == patient_id, PlanGenerationJob.clinic_id == clinic_id)
    held, abandoned = _scan(db, scope, _now(now))
    if held is not None:
        return held
    for row, disposition in abandoned:
        record_abandonment(db, row, disposition, released_by_job_id=released_by_job_id)
    return None


def record_abandonment(db, job, disposition: DispatchDisposition, *, released_by_job_id: str) -> bool:
    """Write the dead job's abandonment record once. Technical facts only."""
    already = db.query(PlanGenerationEvent.id).filter(
        PlanGenerationEvent.job_id == job.id, PlanGenerationEvent.event_type == ABANDONED_EVENT
    ).first()
    if already is not None:
        return False
    rows = {
        row.id: row
        for row in db.query(PlanGenerationCall).filter(
            PlanGenerationCall.id.in_([c.id for c in disposition.possibly_billed])
        )
    }
    calls = [_possible_cost(c, rows.get(c.id)) for c in disposition.possibly_billed]
    priced = [c["possible_cost_usd"] for c in calls]
    db.add(
        PlanGenerationEvent(
            job_id=job.id,
            from_state=job.status,
            to_state=job.status,
            event_type=ABANDONED_EVENT,
            meta={
                "version": 1,
                "disposition": "abandoned_possibly_billed",
                "replay_authorized": False,
                "released_by_job_id": released_by_job_id,
                "in_flight_grace_s": IN_FLIGHT_GRACE_SECONDS,
                "calls": calls,
                "never_sent_dispatches": len(disposition.never_sent),
                # Summed only when every call could be priced; else unknown.
                "possible_cost_usd": (
                    round(sum(priced), 6) if priced and None not in priced else None
                ),
            },
        )
    )
    db.flush()
    return True


def _possible_cost(call: PhysicalCall, row) -> dict[str, Any]:
    """What the abandoned request may have cost, from what it carried.

    A row whose provider reported usage has a recorded cost, and that is its
    cost. Otherwise input tokens are counted from the reserved request artifact
    and output is bounded by its recorded ceiling; dollars only when the row
    names the model that served it, at that vendor's full rates (no cache
    discount): an upper bound, never a measurement.
    """
    input_tokens = None
    artifact = getattr(row, "request_json", None)
    if isinstance(artifact, dict):
        import json

        from app.features.plan_generation.application.context_estimator import count_tokens

        system = artifact.get("system") or []
        text = system if isinstance(system, str) else "\n".join(
            str(block.get("text", "")) for block in system if isinstance(block, dict)
        )
        input_tokens = (
            count_tokens(text)
            + count_tokens(str(artifact.get("user_message") or ""))
            + count_tokens(json.dumps(artifact.get("tool_schema") or {}, sort_keys=True))
        )
    output_cap = getattr(row, "max_output_tokens", None)
    usage_recorded = getattr(row, "input_tokens", None) is not None
    recorded_cost = getattr(row, "estimated_cost_usd", None)
    from .wire_spend_budget import reserved_usage

    reserved = reserved_usage(getattr(row, "provider_observation_json", None))
    if usage_recorded and recorded_cost is not None:
        possible, basis = round(float(recorded_cost), 6), "recorded"
    elif reserved is not None:
        # C4-4: the wire reservation is what went on the wire, priced at the
        # tier requested. The row of an unanswered request names no model,
        # and the request-size estimate below prices Standard rates only.
        possible, basis = round(reserved["estimated_cost_usd"], 6), "wire_reservation"
    else:
        possible = _price(
            getattr(row, "provider", None), getattr(row, "model", None), input_tokens, output_cap
        )
        basis = "request_estimate" if possible is not None else None
    return {
        "call_id": call.id,
        "stage": call.stage,
        "outcome": call.outcome,
        "started_at": call.started_at.isoformat() if call.started_at else None,
        "deadline_s": call.deadline_s,
        "in_flight_until": call.in_flight_until.isoformat() if call.in_flight_until else None,
        "usage_recorded": usage_recorded,
        "input_tokens_estimate": input_tokens,
        "output_tokens_cap": output_cap,
        "possible_cost_usd": possible,
        "cost_basis": basis,
    }


def _price(provider, model, input_tokens, output_tokens) -> float | None:
    if not model or input_tokens is None or not output_tokens:
        return None
    vendor = str(provider or "").lower()
    try:
        if vendor.startswith("openai"):
            from .openai_provider import _estimate_cost

            return round(float(_estimate_cost(model, input_tokens, output_tokens, 0)), 6)
        if vendor.startswith("anthropic"):
            from .anthropic_provider import _estimate_cost as _claude_cost

            return round(float(_claude_cost(model, input_tokens, output_tokens, 0)), 6)
        # Only the routed provider has an adapter (LM-23); any other vendor's
        # possible cost is stated as unknown, never guessed.
    except Exception:  # noqa: BLE001 - an unpriced estimate is stated as unknown
        return None
    return None
