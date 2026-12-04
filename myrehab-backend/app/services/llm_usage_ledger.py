"""Write-ahead ledger for every host (non-plan) paid provider request (D4).

The plan-generation engine reserves each request in `plan_generation_calls`
before it leaves the process. The host's own provider calls (the shared
LLMRouter for education cards, board questions, clinical cases, support,
translation backfill; the guideline embedding search) wrote one
`llm_usage_logs` row AFTER a successful answer: a timed-out or failed request
left nothing, and the SDK's default retries (max_retries=2) sent more requests
than any row recorded. With the scheduler on, those paths run unattended.

Here every PHYSICAL request gets its `llm_usage_logs` row first, as
`outcome='pending'` (cost unknown), and the request is sent only once that row
is committed: no row, no request. The row is finalised with the outcome
(completed / timeout / provider_error / cancelled), the provider-reported
tokens, the price and the latency. `physical_call_id` stays NULL, so the cost
alert counts these rows once, as `other_llm_usage`, pending ones as calls of
unknown cost. Attribution (clinic, patient, endpoint) comes from the caller
through `attribution()`; with none, the row is platform spend (clinic NULL).

Rows are written on their own short-lived session as a platform write, never
inside the caller's transaction.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import time
from contextlib import contextmanager
from typing import Any, Awaitable, Callable, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")

_ATTRIBUTION: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "llm_usage_attribution", default=None
)


class UnledgeredDispatchError(RuntimeError):
    """The ledger row could not be written, so the request was not sent."""


@contextmanager
def attribution(*, endpoint: str, clinic_id: int | None = None, patient_id: int | None = None):
    """Who pays for the requests made inside this block."""
    token = _ATTRIBUTION.set({"endpoint": endpoint, "clinic_id": clinic_id, "patient_id": patient_id})
    try:
        yield
    finally:
        _ATTRIBUTION.reset(token)


def _session_factory():
    from app.db.database import SessionLocal

    return SessionLocal()


@contextmanager
def _platform_session():
    from app.db.rls_session import reset_current_clinic, reset_web_scope, set_current_clinic, set_web_scope

    clinic_token = set_current_clinic(None)
    scope_token = set_web_scope(False)
    db = _session_factory()
    try:
        yield db
    finally:
        db.close()
        reset_web_scope(scope_token)
        reset_current_clinic(clinic_token)


def _engine_version() -> str | None:
    try:
        from app.core.runtime_identity import engine_version_label
    except ImportError:  # a host build without the engine overlay
        return None
    return engine_version_label()


def _insert_pending(provider: str, model: str, who: dict[str, Any]) -> int:
    from sqlalchemy import null

    from app.models.llm_usage_log import LLMUsageLog

    with _platform_session() as db:
        row = LLMUsageLog(
            provider=provider or "unknown",
            model=model or "",
            endpoint=who.get("endpoint") or "unattributed",
            clinic_id=who.get("clinic_id"),
            patient_id=who.get("patient_id"),
            outcome="pending",
            success=False,
            usage_basis="unknown",
            input_tokens=null(),
            output_tokens=null(),
            total_tokens=null(),
            estimated_cost_usd=null(),
            latency_ms=0,
            engine_version=_engine_version(),
        )
        db.add(row)
        db.commit()
        return int(row.id)


def _finalise(row_id: int, values: dict[str, Any]) -> None:
    from app.models.llm_usage_log import LLMUsageLog

    with _platform_session() as db:
        db.query(LLMUsageLog).filter(LLMUsageLog.id == row_id, LLMUsageLog.outcome == "pending").update(
            values, synchronize_session=False
        )
        db.commit()


def _outcome(exc: BaseException) -> str:
    if isinstance(exc, asyncio.CancelledError):
        return "cancelled"
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return "timeout"
    return "provider_error"


async def ledger_call(
    provider: str,
    model: str,
    send: Callable[[], Awaitable[T]],
    *,
    usage: Callable[[T], tuple[int | None, int | None]],
    price: Callable[[int, int], float | None] | None = None,
    endpoint: str | None = None,
) -> T:
    """Reserve, send ONE physical request, finalise. `send` is called only after the row exists."""
    from app.core.db_thread import db_in_thread

    who = dict(_ATTRIBUTION.get() or {})
    if endpoint is not None:
        who["endpoint"] = endpoint
    try:
        row_id = await db_in_thread(lambda: _insert_pending(provider, model, who))
    except Exception as exc:  # noqa: BLE001 - fail closed, typed
        raise UnledgeredDispatchError(
            f"{provider}: the usage ledger row could not be written ({type(exc).__name__}); "
            "the request was not sent"
        ) from exc
    started = time.monotonic()
    result: Any = None
    error: BaseException | None = None
    try:
        result = await send()
        return result
    except BaseException as exc:  # noqa: BLE001 - finalised below, always re-raised
        error = exc
        raise
    finally:
        values: dict[str, Any] = {"latency_ms": int((time.monotonic() - started) * 1000)}
        if error is None:
            tokens_in, tokens_out = usage(result)
            known = tokens_in is not None and tokens_out is not None
            values.update(
                outcome="completed",
                success=True,
                input_tokens=tokens_in,
                output_tokens=tokens_out,
                total_tokens=(tokens_in + tokens_out) if known else None,
                estimated_cost_usd=(price(tokens_in, tokens_out) if (price and known) else None),
                usage_basis="provider_reported" if known else "unknown",
            )
        else:
            values.update(outcome=_outcome(error), success=False, error_message=type(error).__name__)
        try:
            await asyncio.shield(db_in_thread(lambda: _finalise(row_id, values)))
        except BaseException:  # noqa: BLE001 - the row stays pending: counted, cost unknown
            logger.exception("llm_usage_ledger_finalise_failed row_id=%s", row_id)
