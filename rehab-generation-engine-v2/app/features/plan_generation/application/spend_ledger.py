"""Every LLM call a generation made, readable AFTER it fails.

THE DEFECT THIS CLOSES
----------------------
`_record_plan_usage` (worker.py) writes the canonical `llm_usage_logs` row from
`outcome.llm_*` — and an outcome only exists when the generation SUCCEEDED. Its
own docstring says so: "This closes that gap on the success path."

So a generation that fails writes NO usage row at all, while the provider bills
every token it generated. Verified live 2026-07-27: a 6-run DeepSeek measurement
produced 4 successes and 2 failures; `llm_usage_logs` held exactly 4 deepseek
rows for the window. The two failed generations — one of which burned 456
seconds and several ceiling-sized calls — cost real money and are invisible to
the admin cost dashboard, `get_cost_summary`, and the 24h cost-alert job.

That is the worst shape of a cost leak: spend that rises precisely when things
go wrong, and is reported as zero.

WHY A CONTEXTVAR
----------------
The worker runs one generation per asyncio task and needs the figures in its
`except` blocks, where no outcome and no response are in scope. Instance state on
the use case would be shared across concurrent jobs and cross-contaminate — the
same write-only-shared-state trap that already shipped a dormant fix in this
feature. A ContextVar is copied per task at creation, so each job accumulates
into its own list and reads back exactly its own spend.

Recording is best-effort by contract: cost accounting must never be able to fail
a generation.
"""

from __future__ import annotations

import logging
from contextvars import ContextVar
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

logger = logging.getLogger(__name__)

_CALLS: ContextVar[list[dict[str, Any]] | None] = ContextVar("plan_spend_calls", default=None)
_PHYSICAL_CALL_ID: ContextVar[int | None] = ContextVar("plan_spend_physical_call_id", default=None)


class SpendTrackingLLMProvider:
    """Single accounting boundary for every plan-generation LLM response.

    Call sites must not decide whether a billed response counts. Wrapping the
    provider leaf once prevents new stages from silently omitting spend and
    prevents retry paths from each inventing their own accounting rules.
    """

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    async def call_with_tool(self, request: Any) -> Any:
        response = await self._inner.call_with_tool(request)
        # The stage lives on the REQUEST (ports.py LLMRequest.generation_stage)
        # and never on the response. This is the only place both objects are in
        # scope, so it is the only place attribution can happen -- and because
        # every plan-generation call passes through this wrapper, a stage added
        # later is attributed automatically rather than by remembering to
        # register it (RC-46).
        record(response, generation_stage=getattr(request, "generation_stage", None))
        return response

    async def preflight(self) -> dict:
        preflight = getattr(self._inner, "preflight", None)
        if not callable(preflight):
            raise AttributeError(f"{type(self._inner).__name__} exposes no preflight()")
        return await preflight()

    def get_status_map(self) -> dict:
        status = getattr(self._inner, "get_status_map", None)
        return status() if callable(status) else {}


def begin() -> None:
    """Start a fresh ledger for THIS task. Call once per generation."""
    _CALLS.set([])


UNATTRIBUTED_STAGE = "unattributed"


def _stage_label(generation_stage: Any) -> str:
    """Never raise, never drop: an unnamed call is bucketed, not discarded.

    Dropping it would make `by_stage` disagree with the flat total, which would
    send someone optimising a stage that is not where the time went -- the exact
    class of error this attribution exists to end.
    """
    if isinstance(generation_stage, str) and generation_stage.strip():
        return generation_stage.strip()
    return UNATTRIBUTED_STAGE


def record(resp: Any, *, generation_stage: Any = None) -> None:
    """Account one physical LLM call, kept or discarded.

    A discarded truncation/forced-tool retry is billed exactly like a kept one,
    so it belongs here. This list is the task's in-memory aggregate, not the
    record of the spend: the durable record is the call's `plan_generation_calls`
    row, and the recording leaf around this wrapper refuses any request with no
    call ledger open (audit A7), so no billed call reaches here unrecorded. Only
    the local fixture, which bills nothing, runs with none. Ignored when this
    aggregate was not opened.

    ``generation_stage`` comes from the REQUEST and is what makes per-stage cost
    and latency answerable at all (RC-46). It is keyword-only and optional so
    that no existing caller breaks, and it is coerced rather than validated so
    telemetry can never fail a clinical generation -- which matters most on the
    long multi-language runs, the ones where attribution is worth having.
    """
    calls = _CALLS.get()
    if calls is None or resp is None or getattr(resp, "replayed", False):
        return
    try:
        calls.append(
            {
                "physical_call_id": _PHYSICAL_CALL_ID.get(),
                "input_tokens": int(getattr(resp, "input_tokens", 0) or 0),
                "output_tokens": int(getattr(resp, "output_tokens", 0) or 0),
                "cache_read_tokens": int(getattr(resp, "cache_read_tokens", 0) or 0),
                # The reasoning-inclusive ceiling is shared between hidden
                # deliberation and the visible answer, and deliberation is what
                # exhausted it in production while output sat at an eighth of
                # the window. Recorded per call so the run states its own
                # thinking cost instead of it being inferred afterwards.
                "reasoning_tokens": int(getattr(resp, "reasoning_tokens", 0) or 0),
                "estimated_cost_usd": float(
                    _call_cost_at_ledger_precision(getattr(resp, "estimated_cost_usd", 0.0))
                ),
                "latency_ms": int(getattr(resp, "latency_ms", 0) or 0),
                "model": str(getattr(resp, "model", "") or ""),
                "generation_stage": _stage_label(generation_stage),
                # A provider may return usage alongside a flagged partial
                # response. It is still one billed dispatch, but failed work.
                **(
                    {"aborted": True, "outcome": "truncated"}
                    if getattr(resp, "truncated", False)
                    else {}
                ),
            }
        )
    except Exception:  # pragma: no cover - accounting must never break a job
        logger.exception("spend_ledger_record_failed")


def record_aborted(
    *,
    stage: Any,
    outcome: str,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    cache_read_tokens: int | None = None,
    reasoning_tokens: int | None = None,
    estimated_cost_usd: float | None = None,
    latency_ms: int = 0,
    model: str = "",
    physical_call: bool = True,
    usage_basis: str | None = None,
) -> None:
    """Account a call that RAISED - timeout, truncation, provider error.

    ``usage_basis="reserved_estimate"`` marks tokens and cost that are the
    request's wire reservation, not the provider's report (OM-3: a dispatched
    request that timed out). Counted as spend, labelled as estimated.

    Production 2026-09-01..02 (audit C-C6): 14 of 41 failures died on such a
    call, billed by the provider and absent from every ledger. Recorded here
    so the job's own cost, `stage_usage_json` and the failed-spend alert
    include it. Tokens are whatever the provider still reported (a truncated
    response carries full usage; a timed-out one carries none).
    """
    calls = _CALLS.get()
    if calls is None:
        return
    try:
        calls.append(
            {
                "physical_call_id": _PHYSICAL_CALL_ID.get(),
                "input_tokens": int(input_tokens) if input_tokens is not None else None,
                "output_tokens": int(output_tokens) if output_tokens is not None else None,
                "cache_read_tokens": int(cache_read_tokens)
                if cache_read_tokens is not None
                else None,
                "reasoning_tokens": int(reasoning_tokens) if reasoning_tokens is not None else None,
                "estimated_cost_usd": float(_call_cost_at_ledger_precision(estimated_cost_usd))
                if estimated_cost_usd is not None
                else None,
                "latency_ms": int(latency_ms or 0),
                "model": str(model or ""),
                "generation_stage": _stage_label(stage),
                "aborted": True,
                "outcome": str(outcome or "provider_error"),
                "physical_call": physical_call,
                **({"usage_basis": usage_basis} if usage_basis else {}),
            }
        )
    except Exception:  # pragma: no cover - accounting must never break a job
        logger.exception("spend_ledger_record_aborted_failed")


def mark_rejected(
    *, stage: Any, physical_call_id: int | None = None, outcome: str = "rejected_output"
) -> None:
    """A completed call whose output the pipeline refused is failed paid work.

    The provider billed it and nothing downstream used it, so the job's usage
    row says so (worker.py writes success = not aborted). The retry that follows
    is then a technical retry (C2), not a hidden second call of the stage.

    ``physical_call_id`` names the exact entry. Concurrent verification batches
    share a stage, so "the latest live entry of the stage" (the fallback when the
    call was not recorded) can be the sibling batch's answer.
    """
    calls = _CALLS.get()
    if not calls:
        return
    label = _stage_label(stage)
    for entry in reversed(calls):
        if (
            entry.get("physical_call_id") == physical_call_id
            if physical_call_id is not None
            else entry.get("generation_stage") == label and not entry.get("aborted")
        ):
            entry.update(aborted=True, outcome=outcome)
            return


def _call_cost_at_ledger_precision(value: Any) -> Decimal:
    """Use the physical row's NUMERIC(...,6) precision before summation.

    Rounding the flat sum after summing full-precision estimates can exceed
    the sum of individually rounded durable calls. That difference is not an
    extra dispatch or unknown spend. PostgreSQL NUMERIC rounds ties away from
    zero, so use the same rule for each call, including half-microdollar ties.
    """
    return Decimal(str(value or 0)).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


def _aggregate_by_stage(calls: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Sum each stage's calls, tokens, latency and cost.

    Every call lands in exactly one bucket, so the breakdown always reconciles
    with the flat totals beside it. A breakdown that does not add up is worse
    than none -- it misdirects the optimisation.
    """
    by_stage: dict[str, dict[str, Any]] = {}
    for call in calls:
        stage = call.get("generation_stage") or UNATTRIBUTED_STAGE
        bucket = by_stage.setdefault(
            stage,
            {
                "calls": 0,
                "pending_calls": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "cache_read_tokens": 0,
                "reasoning_tokens": 0,
                "latency_ms": 0,
                "estimated_cost_usd": Decimal(0),
                "physical_calls": 0,
                "unknown_usage_calls": 0,
                "estimated_usage_calls": 0,
                "cost_is_partial": False,
            },
        )
        if call.get("pending"):
            # This describes the durable row, not whether a provider is still
            # executing after a worker stopped. Billing remains unknown until
            # usage is reported; a pending row is not an aborted outcome.
            bucket["pending_calls"] += 1
        elif call.get("aborted"):
            bucket["aborted_calls"] = bucket.get("aborted_calls", 0) + 1
        else:
            bucket["calls"] += 1
        if call.get("physical_call", True):
            bucket["physical_calls"] += 1
            bucket["unknown_usage_calls"] += int(_usage_unknown(call))
            bucket["estimated_usage_calls"] += int(call.get("usage_basis") == "reserved_estimate")
            bucket["cost_is_partial"] |= call.get("estimated_cost_usd") is None
        for field in (
            "input_tokens",
            "output_tokens",
            "cache_read_tokens",
            "reasoning_tokens",
            "latency_ms",
        ):
            bucket[field] += int(call.get(field, 0) or 0)
        bucket["estimated_cost_usd"] += _call_cost_at_ledger_precision(
            call.get("estimated_cost_usd")
        )
    for bucket in by_stage.values():
        bucket["estimated_cost_usd"] = float(bucket["estimated_cost_usd"])
        bucket["usage_is_estimated"] = bool(bucket["estimated_usage_calls"])
    return by_stage


def _usage_unknown(call: dict[str, Any]) -> bool:
    return any(
        call.get(field) is None for field in ("input_tokens", "output_tokens", "estimated_cost_usd")
    )


def totals() -> dict[str, Any]:
    """Aggregate spend for this generation.

    `model` is the first non-empty model seen: a single generation may cross
    providers via failover, and the row must name the one that actually ran
    rather than the one that was configured.
    """
    calls = _CALLS.get() or []
    model = next((c["model"] for c in calls if c["model"]), "")
    models = list(dict.fromkeys(c["model"] for c in calls if c["model"]))
    return {
        "calls": sum(1 for c in calls if not c.get("aborted")),
        "aborted_calls": sum(1 for c in calls if c.get("aborted")),
        "physical_calls": sum(1 for c in calls if c.get("physical_call", True)),
        "unknown_usage_calls": sum(
            1 for c in calls if c.get("physical_call", True) and _usage_unknown(c)
        ),
        # Calls whose tokens/cost are their reservation, not a provider report
        # (OM-3). Never presented as measured.
        "estimated_usage_calls": sum(
            1 for c in calls if c.get("usage_basis") == "reserved_estimate"
        ),
        "cost_is_partial": any(
            c.get("physical_call", True) and c.get("estimated_cost_usd") is None for c in calls
        ),
        # Canonical per-provider-call facts. Aggregates remain convenient for
        # job/result telemetry, but persistence must use these entries or a
        # mixed-model route is falsely attributed to whichever model ran first.
        # Per-stage attribution. This is what makes "which stage costs the
        # most" a query instead of an archaeology exercise across container
        # logs, and it rides to the job row through the existing
        # job_repo.record_usage on EVERY terminal path -- so a FAILED long
        # multi-language run reports where it spent its time too, which is
        # precisely the run nobody could measure before (RC-46).
        "by_stage": _aggregate_by_stage(calls),
        "call_entries": [dict(call) for call in calls],
        "input_tokens": sum(c["input_tokens"] or 0 for c in calls),
        "output_tokens": sum(c["output_tokens"] or 0 for c in calls),
        "cache_read_tokens": sum(c["cache_read_tokens"] or 0 for c in calls),
        "reasoning_tokens": sum(c["reasoning_tokens"] or 0 for c in calls),
        "estimated_cost_usd": float(
            sum(
                (_call_cost_at_ledger_precision(c.get("estimated_cost_usd")) for c in calls),
                Decimal(0),
            )
        ),
        "latency_ms": sum(c["latency_ms"] for c in calls),
        "model": model,
        "model_route": " -> ".join(models),
    }
