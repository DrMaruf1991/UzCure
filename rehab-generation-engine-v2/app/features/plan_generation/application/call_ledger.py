"""Write-ahead ledger and replay artifacts for every model call (G0).

Two things live here, both task-scoped so concurrent generations never mix:

* `begin(job_id, attempt_no)` opens the per-generation context that the
  recording provider stamps on every row. `begin_evaluation(run_id, cap=...)`
  opens the same kind of context for an evaluation or benchmark run, which
  has no job.
* `infrastructure.call_recorder.RecordingLLMProvider` is the OUTERMOST provider wrapper. It inserts a
  `plan_generation_calls` row with `outcome='pending'` before the request
  leaves the process, awaits the chain, and finalises the row in `finally` -
  completed / truncated / timeout / provider_error / cancelled - with whatever
  the provider still reported. It also tells `spend_ledger` about aborted
  calls, so the job's own cost and per-stage breakdown include the spend the
  provider bills for a call that never returned a usable object.

Recording fails closed at the request reservation: no durable row means no
provider dispatch. Usage finalization is best-effort.

NO LEDGER, NO DISPATCH (audit A7, 2026-10-01). The recording leaf used to write
a row only when a context was bound, and the six-call cap read that same
context, so a caller that never opened one dispatched unrecorded and uncapped:
host evaluation scripts made 384 provider calls ($65.45) that left no row
anywhere, and the daily cost alert saw $34 of about $99. The leaf now refuses a
request with no context open (`UnledgeredDispatchError`) before the network.
The only exemption is the local fixture provider, which never opens a socket
and bills nothing.

Never called from tests with a real provider: the suite's provider doubles
run through this wrapper inside a ledger the test opens, and the DB writes go
through `SessionLocal` exactly like the heartbeat does.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from contextvars import ContextVar
from typing import Any

from app.features.plan_generation.domain.errors import LLMUpstreamError, ToolCallMissingError

logger = logging.getLogger(__name__)

_CONTEXT: ContextVar[dict[str, Any] | None] = ContextVar("plan_call_ledger_context", default=None)

# An evaluation run's rows live in the same ledger as a job's, under a key no
# job id can take: job ids are uuid4().hex, and ':' is not a hex digit. Every
# job-side reader selects rows by an exact job id or a join to
# plan_generation_jobs, so a run's rows never enter a job's budget, settlement
# or recovery. The key fits job_id String(36) in both spend tables.
EVALUATION_PURPOSE = "evaluation"
EVALUATION_LEDGER_PREFIX = "eval:"

# Outcomes of a reserved row whose request was refused locally before the wire:
# the measured input did not fit, or the wire spend reservation refused it. No
# vendor received it, so it is no physical request: it bills nothing and takes
# none of the job's five requests (C4-3). The one definition every counter and
# usage reader uses.
# Outcomes of a reserved request that provably never reached the wire. They
# hold no quota, price nothing and are no failed paid call. `claim_lost`: the
# claim stopped being current between the row and the wire reservation.
NEVER_SENT_OUTCOMES = frozenset({"context_overflow", "budget_refused", "claim_lost"})
_EVALUATION_RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,30}")


class UnledgeredDispatchError(LLMUpstreamError):
    """A provider request with no call ledger open, refused before the network.

    Raised by the recording leaf (infrastructure.call_recorder) like the
    seventh-dispatch refusal: no row was reserved and nothing left the process.
    Deterministic, so never retried, never failed over, never a breaker
    failure. A paid request runs inside a claimed job (`begin`) or an
    evaluation run (`begin_evaluation`).
    """

    code = "UNLEDGERED_DISPATCH"
    physical_call = False


def begin(
    job_id: str,
    attempt_no: int | None = None,
    *,
    prior_physical_calls: int = 0,
    physical_call_cap: int | None = None,
    call_floor: int = 0,
    presentation_usage: dict[str, Any] | None = None,
    generation_stages: tuple[str, ...] | None = None,
) -> None:
    """Open the call ledger for THIS task's generation.

    `prior_physical_calls` counts the whole job, including pending reservations.
    Presentation usage is loaded separately so its dedicated slots cannot buy
    clinical work. Neither a restart nor a service wait resets either quota.
    `physical_call_cap=None` leaves the in-memory precheck to the durable leaf.
    `generation_stages` is THE JOB'S stage contract (generation_strategy.stages_for
    of the job row's strategy), the same set the durable leaf enforces; None is
    the production contract. The in-memory precheck reads it, so it can never
    refuse a stage the leaf admits (staging 2026-10-16: four single_llm jobs
    refused in the precheck, which named the three-stage tuple by itself).
    """
    _CONTEXT.set(
        {
            "job_id": job_id,
            "attempt_no": int(attempt_no or 1),
            "next_index": 0,
            # Rows of THIS context finalised as never sent (NEVER_SENT_OUTCOMES):
            # `next_index` orders rows, this un-counts the ones no vendor received.
            "never_sent": 0,
            "prior_physical_calls": int(prior_physical_calls or 0),
            "physical_call_cap": physical_call_cap,
            "generation_stages": tuple(generation_stages) if generation_stages else None,
            "call_floor": int(call_floor or 0),
            "presentation_counts": dict((presentation_usage or {}).get("counts") or {}),
            "presentation_completed": list((presentation_usage or {}).get("completed") or []),
        }
    )


def possibly_sent(row: Any, attempt_no: int | None) -> bool:
    """Whether this ledger row's request may have reached the provider: THE one
    answer the recorder's stage and cap checks, the worker's prior-call count and
    the unresolved-dispatch disclosure all read (they disagreed: a re-claim
    re-bought AUTHOR for a row the worker still counted, so VERIFY was refused
    and the answer just paid for was thrown away; fork A, 2026-10-09).

    Refused before the wire (NEVER_SENT_OUTCOMES): never sent. A `pending` row of
    an EARLIER attempt that was written by the recording leaf (it carries a
    reservation_token) and holds no wire reservation was never sent either: the
    paid adapter reserves before it opens the stream (openai_provider ->
    reserve_wire_budget), and a reservation refuses any row whose attempt is not
    the current one, so that row can never be sent later. A row with no
    reservation_token predates the wire budget: nothing proves it unsent, as
    wire_spend_budget also holds. A pending row of the CURRENT attempt counts: it
    may be in flight.
    """
    if row.outcome in NEVER_SENT_OUTCOMES:
        return False
    if (
        row.outcome == "pending"
        and attempt_no is not None
        and int(row.attempt_no or 0) < int(attempt_no)
        and getattr(row, "reservation_token", None) is not None
        and not (getattr(row, "provider_observation_json", None) or {}).get("budget_reservation")
    ):
        return False
    return True


def physical_calls_made(ctx: dict[str, Any] | None) -> int:
    """Physical requests this ledger context has reserved, never-sent rows excluded."""
    ctx = ctx or {}
    return (
        int(ctx.get("prior_physical_calls") or 0)
        + int(ctx.get("next_index") or 0)
        - int(ctx.get("never_sent") or 0)
    )


def begin_evaluation(run_id: str, *, cap: int) -> str:
    """Open the call ledger for an evaluation or benchmark run, which has no job.

    Every provider request this task makes (and the tasks it starts) is
    reserved as a `plan_generation_calls` row under job_id `eval:<run_id>`
    before it is sent, counted against `cap` exactly as a job's requests are
    counted against its own (durably: reopening the run does not reset what it
    has spent), settled with the provider's usage, and replayed into
    `llm_usage_logs` as endpoint "evaluation", so the cost alert and usage
    accounting see it. No job row is created or needed. Opens a fresh spend
    ledger too, so `spend_ledger.totals()` reports this run alone.

    `run_id` names the run in every row (letters, digits, '.', '_', '-'; at
    most 31 characters, so the key fits job_id). `cap` is 1..6: one run buys
    at most what one generation may. Returns the ledger key.
    """
    from app.features.plan_generation.application import spend_ledger
    from app.features.plan_generation.application.dispatch_budget import (
        MAX_PHYSICAL_CALLS_PER_JOB,
    )

    if not isinstance(run_id, str) or not _EVALUATION_RUN_ID.fullmatch(run_id):
        raise ValueError(
            "run_id must be 1-31 characters of letters, digits, '.', '_' or '-', "
            f"starting with a letter or digit; got {run_id!r}"
        )
    if (
        isinstance(cap, bool)
        or not isinstance(cap, int)
        or not 1 <= cap <= MAX_PHYSICAL_CALLS_PER_JOB
    ):
        raise ValueError(
            f"cap must be an int from 1 to {MAX_PHYSICAL_CALLS_PER_JOB} (a job's limit); "
            f"got {cap!r}"
        )
    key = EVALUATION_LEDGER_PREFIX + run_id
    spend_ledger.begin()
    _CONTEXT.set(
        {
            "job_id": key,
            "attempt_no": 1,
            "next_index": 0,
            "never_sent": 0,
            # The durable count in the reservation is the authority, exactly
            # as for a re-claimed job; this is only the in-memory pre-check.
            "prior_physical_calls": 0,
            "physical_call_cap": cap,
            "purpose": EVALUATION_PURPOSE,
            "run_id": run_id,
        }
    )
    return key


def is_evaluation(ctx: dict[str, Any] | None) -> bool:
    """Whether this ledger context belongs to an evaluation run rather than a job."""
    return bool(ctx) and ctx.get("purpose") == EVALUATION_PURPOSE


def current() -> dict[str, Any] | None:
    return _CONTEXT.get()


# ── Embedding requests (registry retrieval) ─────────────────────────────────
#
# AN EMBEDDING REQUEST IS A PHYSICAL PAID REQUEST, NOT A GENERATION CALL. It is
# recorded write-ahead like every model call (no ledger, no dispatch), but in
# its own table, `retrieval_embedding_calls`, so the generation ledger's
# semantics are unchanged by construction: the three logical calls, the job's
# physical-call cap and the logical-call contract read `plan_generation_calls`
# only, and an embedding row can never take one of a job's request slots.
#
# Two contexts admit an embedding request:
#   * an open generation or evaluation ledger (`begin` / `begin_evaluation`):
#     query embeddings for that job, attributed to its job id;
#   * an embedding run (`begin_embedding_run`): the offline/admin registry
#     refresh, which has no job.
# Anything else is refused before the network, exactly as the generation leaf
# refuses an unledgered dispatch (audit A7).

EMBEDDING_LEDGER_PREFIX = "embed:"
_EMBEDDING_RUN: ContextVar[dict[str, Any] | None] = ContextVar(
    "plan_embedding_run_context", default=None
)
#: Query-embedding requests one generation may make (one batched request per
#: retrieval, one technical retry). A cost bound, not a clinical rule.
MAX_QUERY_EMBEDDING_REQUESTS_PER_JOB = 2
#: Requests one registry refresh run may make. 2,461 search documents fit in a
#: handful of batches; the bound stops a runaway loop, not a normal run.
MAX_REGISTRY_EMBEDDING_REQUESTS_PER_RUN = 64


def begin_embedding_run(run_id: str, *, cap: int = MAX_REGISTRY_EMBEDDING_REQUESTS_PER_RUN) -> str:
    """Open the embedding ledger for an offline/admin run (no job). Returns its key."""
    if not isinstance(run_id, str) or not _EVALUATION_RUN_ID.fullmatch(run_id):
        raise ValueError(
            "run_id must be 1-31 characters of letters, digits, '.', '_' or '-', "
            f"starting with a letter or digit; got {run_id!r}"
        )
    if isinstance(cap, bool) or not isinstance(cap, int) or not 1 <= cap <= MAX_REGISTRY_EMBEDDING_REQUESTS_PER_RUN:
        raise ValueError(f"cap must be an int from 1 to {MAX_REGISTRY_EMBEDDING_REQUESTS_PER_RUN}; got {cap!r}")
    key = EMBEDDING_LEDGER_PREFIX + run_id
    _EMBEDDING_RUN.set({"ledger_key": key, "job_id": None, "requests": 0, "cap": cap})
    return key


def end_embedding_run() -> None:
    _EMBEDDING_RUN.set(None)


def embedding_run_active() -> bool:
    """Whether embedding requests are recorded under an offline/admin run (no generation budget)."""
    return _EMBEDDING_RUN.get() is not None


def embedding_ledger() -> dict[str, Any] | None:
    """The context an embedding request is recorded under, or None (refuse).

    Returns a mutable dict with `ledger_key`, `job_id` (None outside a job),
    `requests` (made so far in this context) and `cap`.
    """
    run = _EMBEDDING_RUN.get()
    if run is not None:
        return run
    ctx = _CONTEXT.get()
    if ctx is None:
        return None
    # The generation context carries the embedding counter in its own key, so
    # the generation counters (`next_index`, `never_sent`) are never touched.
    state = ctx.setdefault(
        "embedding",
        {
            "ledger_key": str(ctx["job_id"]),
            "job_id": None if is_evaluation(ctx) else str(ctx["job_id"]),
            "requests": 0,
            "cap": MAX_QUERY_EMBEDDING_REQUESTS_PER_JOB,
        },
    )
    return state


def prompt_sha(req: Any) -> str:
    """Stable identity of what was sent: system blocks + user message + schema + tool.

    Keyed without decrypting anything, so the replay provider can find the
    recorded answer for an identical request from the row alone.
    """
    digest = hashlib.sha256()
    for part in (
        json.dumps(getattr(req, "system", None), sort_keys=True, ensure_ascii=False, default=str),
        str(getattr(req, "user_message", "")),
        json.dumps(getattr(req, "tool_schema", None), sort_keys=True, default=str),
        str(getattr(req, "tool_name", "")),
    ):
        digest.update(part.encode("utf-8", "replace"))
        digest.update(b"\x00")
    return digest.hexdigest()


def request_artifact(req: Any) -> dict[str, Any]:
    return {
        "system": getattr(req, "system", None),
        "user_message": getattr(req, "user_message", ""),
        "tool_schema": getattr(req, "tool_schema", None),
        "tool_name": getattr(req, "tool_name", ""),
        "max_output_tokens": getattr(req, "max_output_tokens", None),
        "thinking_effort": getattr(req, "thinking_effort", None),
        "routing_tier": getattr(req, "routing_tier", None),
        "deadline_s": getattr(req, "deadline_s", None),
        "generation_stage": getattr(req, "generation_stage", None),
        "complexity_class": getattr(req, "complexity_class", None),
        "technical_attempt_limit": getattr(req, "technical_attempt_limit", None),
    }


def _classify_exception(exc: BaseException) -> str:
    if isinstance(exc, asyncio.CancelledError):
        return "cancelled"
    if getattr(exc, "dispatched", True) is False:
        # Refused before the wire (ClaimNotCurrentError): never a sent request.
        return "claim_lost"
    if (
        isinstance(exc, (asyncio.TimeoutError, TimeoutError))
        or getattr(exc, "code", "") == "LLM_TIMEOUT"
    ):
        return "timeout"
    if getattr(exc, "code", "") == "CONTEXT_OVERFLOW":
        return "context_overflow"
    if getattr(exc, "code", "") == "GENERATION_SPEND_CAP_REACHED":
        return "budget_refused"
    if getattr(exc, "code", "") == "LLM_DEGENERATE_OUTPUT":
        # Before the ToolCallMissingError branch it subclasses: an aborted
        # degenerate stream is not a truncation (outcome is String(16)).
        return "degenerate"
    if isinstance(exc, ToolCallMissingError):
        # Only an answer cut at its output ceiling is a truncation (C4-5, A10).
        # The adapter raises the same class for an answer that ended incomplete
        # for another reason, was not JSON, was not an object, or carried no
        # tool call: billed, complete as far as the vendor is concerned, and
        # not structured. Recorded as `truncated`, replay re-raised it as
        # LLM_TRUNCATED and recovery bought a larger ceiling for it.
        if getattr(exc, "code", "") == "LLM_TRUNCATED":
            return "truncated"
        return "invalid_output"
    return "provider_error"


def _usage_from(obj: Any) -> dict[str, Any]:
    """Token/cost fields from a response, or from the `usage` a provider attached to an exception."""
    if obj is None:
        return {}
    src = getattr(obj, "usage", None) if not hasattr(obj, "input_tokens") else obj
    if src is None:
        return {}
    get = (lambda k: src.get(k)) if isinstance(src, dict) else (lambda k: getattr(src, k, None))
    out: dict[str, Any] = {}
    for key, col in (
        ("input_tokens", "input_tokens"),
        ("cache_read_tokens", "cached_tokens"),
        ("cached_tokens", "cached_tokens"),
        ("output_tokens", "output_tokens"),
        ("reasoning_tokens", "reasoning_tokens"),
        ("latency_ms", "latency_ms"),
        ("estimated_cost_usd", "estimated_cost_usd"),
        ("model", "model"),
        ("provider", "provider"),
    ):
        value = get(key)
        if value is not None and col not in out:
            out[col] = value
    return out
