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
) -> None:
    """Open the call ledger for THIS task's generation.

    `prior_physical_calls` counts every durable reservation for this job.
    Re-claiming or manually retrying the same job never resets its budget.
    `physical_call_cap=None` applies no cap.
    """
    _CONTEXT.set(
        {
            "job_id": job_id,
            "attempt_no": int(attempt_no or 1),
            "next_index": 0,
            "prior_physical_calls": int(prior_physical_calls or 0),
            "physical_call_cap": physical_call_cap,
        }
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
        return "truncated"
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
