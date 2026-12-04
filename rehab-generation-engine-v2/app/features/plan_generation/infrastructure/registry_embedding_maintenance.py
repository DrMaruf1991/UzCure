"""Keep the stored registry vectors current, automatically, and say when they are not.

SILENT-1 (2026-10-05). The vector table (v1180) was written only by a manual
script (scripts/embed_registry.py), so a registry edit, a new row or a fresh
database left rows without a current vector, and retrieval ranked the rest by
meaning without saying a part of the library was missing.

Each worker process runs `run_registry_embedding_maintenance` on a fixed
interval (jobs/worker.py `_registry_embedding_loop`):

  * incremental: only rows whose search document hash differs from the stored
    one (or that have none) are embedded;
  * ledgered: every physical request runs under an embedding run
    (`call_ledger.begin_embedding_run`, purpose registry_embedding) through the
    write-ahead `RecordingEmbeddingProvider`;
  * bounded: at most MAX_REGISTRY_EMBEDDING_REQUESTS_PER_RUN requests per run;
    the remainder is named and taken by the next run;
  * gated: a paid provider is used only where the one paid-call gate is open
    (real_api_gate.closed_reason: a deployed ENVIRONMENT or a declared REAL_API_GATE,
    which staging uses because it runs ENVIRONMENT=development); elsewhere nothing is sent and
    the condition says so. The OpenAI adapter's REAL_API_GATE still applies;
  * single-flight: on PostgreSQL one process at a time (advisory lock), released on every path
    including a pass cancelled while it takes the lock. A process that finds the lock held reads
    who holds it: a peer's live pass is recorded as `last_attempt`; a lock held past the pass
    budget, or kept by a session that has moved on (a leaked flight), is degraded and alerted.

The last observation is this process's `registry_retrieval_condition()`,
published on /health (config_contract.attestation); a degraded condition in a
deployed environment is an operator alert (REGISTRY_SEMANTIC_SEARCH_DEGRADED).
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any

from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.application.operator_alert import operator_alert
from app.features.plan_generation.infrastructure.registry_search_document import content_sha256
from app.features.plan_generation.infrastructure.registry_vector_store import (
    REFRESH_BATCH_SIZE,
    refresh_registry_embeddings,
)

logger = logging.getLogger(__name__)

#: pg advisory lock key of the refresh (any constant bigint; "rgemb" in ASCII).
_ADVISORY_KEY = 0x7267656D62
_LOCAL_LOCK: asyncio.Lock | None = None

_CONDITION: dict[str, Any] = {"state": "not_observed", "observed_at": None}

#: The longest a pass may run: the worker abandons a pass after this (jobs/worker.py
#: _EMBEDDING_PASS_TIMEOUT_SECONDS must not exceed it; a guard test binds the two).
PASS_BUDGET_SECONDS = 600.0
#: Slack for the release that follows an abandoned pass, before a held lock is called stuck.
LOCK_GRACE_SECONDS = 60.0


def _paid_calls_open() -> bool:
    """Whether real requests are this environment's behaviour: the one paid-call gate
    (real_api_gate.closed_reason), never a second reading of the ENVIRONMENT label."""
    from app.features.plan_generation.infrastructure import real_api_gate

    return real_api_gate.closed_reason() is None


def _code(value: str) -> str:
    return "".join(ch if (ch.isalnum() or ch in "_:-.") else "_" for ch in value)[:80]


def _record(condition: dict[str, Any]) -> dict[str, Any]:
    condition = {**condition, "observed_at": datetime.now(timezone.utc).isoformat()}
    _CONDITION.clear()
    _CONDITION.update(condition)
    if condition.get("state") == "degraded":
        line = (
            "registry_embedding_degraded reason=%s model=%s rows=%s current=%s"
        )
        args = (
            condition.get("reason"), condition.get("embedding_model"), condition.get("rows"),
            condition.get("rows_with_current_vector"),
        )
        if condition.get("alert"):
            operator_alert(
                "REGISTRY_SEMANTIC_SEARCH_DEGRADED",
                scope="maintenance",
                reason=_code(str(condition.get("reason") or "unknown")),
                rows=int(condition.get("rows") or 0),
                rows_with_current_vector=int(condition.get("rows_with_current_vector") or 0),
            )
        else:
            logger.warning(line, *args)
    return dict(condition)


def note_maintenance_failure(reason: str) -> dict[str, Any]:
    """A pass that failed or timed out outside its own handling (worker loop)."""
    return _record({**_CONDITION, "state": "degraded", "reason": _code(reason),
                    "alert": _paid_calls_open()})


def registry_retrieval_condition() -> dict[str, Any]:
    """This process's last observation of registry meaning search, for /health."""
    from app.features.plan_generation.settings import get_plan_v2_settings

    out = dict(_CONDITION)
    out.pop("alert", None)
    age = None
    try:
        if out.get("observed_at"):
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(out["observed_at"])).total_seconds()
    except (TypeError, ValueError):
        age = None
    out["observation_age_seconds"] = None if age is None else round(age, 1)
    try:
        settings = get_plan_v2_settings()
        out["embedding_model"] = out.get("embedding_model") or (
            settings.PLAN_GENERATION_EMBEDDING_MODEL or None
        )
        out["refresh_interval_seconds"] = settings.PLAN_GENERATION_EMBEDDING_REFRESH_INTERVAL_SECONDS
    except Exception as exc:  # noqa: BLE001 - health never raises
        out.setdefault("embedding_model", None)
        out["settings_error"] = type(exc).__name__
    # An observation older than two intervals plus a pass is not this process's current view: no
    # pass of its own has completed since (it kept losing the race, or its loop is gone).
    interval = float(out.get("refresh_interval_seconds") or 900)
    out["observation_stale"] = age is None or age > 2 * interval + PASS_BUDGET_SECONDS
    return out


def _coverage(rows: list[Any], stored: dict[str, str]) -> dict[str, int]:
    current = sum(1 for row in rows if stored.get(row.exercise_id) == content_sha256(row))
    present = sum(1 for row in rows if row.exercise_id in stored)
    return {
        "rows": len(rows),
        "rows_with_current_vector": current,
        "rows_with_stale_vector": present - current,
        "rows_without_vector": len(rows) - present,
    }


async def maintain_registry_embeddings(
    *,
    rows: Any,
    store: Any,
    provider: Any,
    batch_size: int = REFRESH_BATCH_SIZE,
    max_requests: int = call_ledger.MAX_REGISTRY_EMBEDDING_REQUESTS_PER_RUN,
) -> dict[str, Any]:
    """One maintenance pass over `rows` (a RegistryRowSource). Returns the condition."""
    model = provider.model
    base: dict[str, Any] = {"embedding_model": model, "embedded": 0, "requests": 0}
    started = time.monotonic()
    deployed = _paid_calls_open()
    try:
        current_rows = await rows.rows()
        stored = await asyncio.to_thread(store.stored_hashes, model=model)
    except Exception as exc:  # noqa: BLE001 - named, alerted, retried next interval
        return _record({**base, "state": "degraded", "reason": f"read_failed:{type(exc).__name__}",
                        "alert": deployed})
    before = _coverage(current_rows, stored)
    todo = [row for row in current_rows if stored.get(row.exercise_id) != content_sha256(row)]
    if not todo:
        return _record({**base, **before, "state": "current"})
    if not (deployed or getattr(provider, "is_fixture", False)):
        # A paid request is made only where the one paid-call gate is open: a deployed
        # environment or a declared REAL_API_GATE (staging runs ENVIRONMENT=development).
        return _record({**base, **before, "state": "degraded",
                        "reason": "auto_refresh_not_permitted_in_environment", "alert": False})
    batch = max(1, int(batch_size))
    taken = todo[: batch * max_requests]
    run_id = f"auto-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{os.getpid()}"
    call_ledger.begin_embedding_run(run_id, cap=max_requests)
    try:
        report = await refresh_registry_embeddings(taken, store=store, provider=provider, batch_size=batch)
    except Exception as exc:  # noqa: BLE001 - named, alerted, retried next interval
        return _record({**base, **before, "state": "degraded",
                        "reason": f"refresh_failed:{type(exc).__name__}", "alert": True})
    finally:
        call_ledger.end_embedding_run()
    after = _coverage(current_rows, await asyncio.to_thread(store.stored_hashes, model=model))
    condition = {
        **base, **after,
        "embedded": report.embedded,
        "requests": report.requests,
        "run_id": run_id,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }
    if after["rows_with_current_vector"] == after["rows"]:
        return _record({**condition, "state": "current"})
    return _record({**condition, "state": "degraded", "reason": "rows_pending_next_run", "alert": True})


class _SingleFlight:
    """One refresh at a time: a PostgreSQL advisory lock, or a process lock elsewhere."""

    def __init__(self) -> None:
        self._conn = None
        self.acquired = False

    def __enter__(self) -> "_SingleFlight":
        from sqlalchemy import text

        from app.db.database import engine

        if engine.dialect.name != "postgresql":
            self.acquired = True
            return self
        self._conn = engine.connect()
        # NEW-4: the lock is session-level, so the session must never outlive this flight. A
        # pooled session that went back to the pool with it (a release that never ran) held the
        # lock for every later pass in every process (staging, since the 2026-10-10 boot). A
        # detached connection is closed, not pooled, when the flight ends or is lost, and
        # PostgreSQL releases a session's advisory locks when the session ends.
        self._conn.detach()
        try:
            self.acquired = bool(
                self._conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": _ADVISORY_KEY}).scalar()
            )
        except BaseException:
            self._conn.close()
            self._conn = None
            raise
        return self

    def __exit__(self, *exc: Any) -> None:
        if self._conn is None:
            return
        try:
            if self.acquired:
                from sqlalchemy import text

                self._conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": _ADVISORY_KEY})
        finally:
            self._conn.close()


def _lock_holder() -> dict[str, Any] | None:
    """The session holding the refresh lock, read from the catalogue (PostgreSQL only)."""
    from sqlalchemy import text

    from app.db.database import engine

    if engine.dialect.name != "postgresql":
        return None
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT a.pid, host(a.client_addr) AS client_addr, a.state, a.query, "
                "EXTRACT(EPOCH FROM (clock_timestamp() - a.state_change))::float8 AS held_seconds "
                "FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid "
                "WHERE l.locktype = 'advisory' AND l.granted AND l.objsubid = 1 "
                "AND l.classid::bigint = :hi AND l.objid::bigint = :lo LIMIT 1"
            ),
            {"hi": _ADVISORY_KEY >> 32, "lo": _ADVISORY_KEY & 0xFFFFFFFF},
        ).mappings().first()
    return dict(row) if row else None


def _classify_holder(holder: dict[str, Any] | None) -> tuple[str, str | None]:
    """(outcome, degraded reason or None) for a lock this process could not take.

    The flight's session runs nothing between `pg_try_advisory_lock` and the unlock, so a holder
    whose last statement is anything else kept the lock after its flight was lost (a leak). A
    holder still on the lock statement is a live pass unless it has outlived the pass budget.
    """
    if holder is None:
        return "peer_finished", None
    query = holder.get("query")
    if not query or "insufficient privilege" in str(query):
        return "holder_unreadable:insufficient_privilege", None
    if "pg_try_advisory_lock" not in str(query).lower():
        return "lock_leaked", "refresh_lock_leaked"
    held = holder.get("held_seconds")
    if held is not None and float(held) > PASS_BUDGET_SECONDS + LOCK_GRACE_SECONDS:
        return "lock_held_past_pass_budget", "refresh_lock_held_past_pass_budget"
    return "peer_refreshing", None


async def _note_lock_held(model: str | None) -> dict[str, Any]:
    """Record why this pass did not run; never present the previous pass as this one."""
    try:
        holder = await asyncio.to_thread(_lock_holder)
        outcome, reason = _classify_holder(holder)
    except Exception as exc:  # noqa: BLE001 - named in the condition, never guessed
        holder, outcome, reason = None, f"holder_unreadable:{type(exc).__name__}", None
    summary = {k: (holder or {}).get(k) for k in ("pid", "client_addr", "state", "held_seconds")}
    attempt = {"at": datetime.now(timezone.utc).isoformat(), "outcome": outcome, "holder": summary}
    if reason:
        return _record({**_CONDITION, "state": "degraded", "reason": reason,
                        "embedding_model": _CONDITION.get("embedding_model") or model,
                        "alert": True, "last_attempt": attempt})
    logger.info(
        "registry_embedding_refresh_deferred outcome=%s holder_pid=%s held_seconds=%s",
        outcome, summary["pid"], summary["held_seconds"],
    )
    _CONDITION["last_attempt"] = attempt
    return dict(_CONDITION)


async def _take_flight() -> "_SingleFlight":
    """Take the single-flight in a thread; if this pass is cancelled meanwhile, release what the
    thread takes. The thread cannot be stopped, so without this a cancelled pass left the lock on a
    pooled connection and every later pass, in every process, skipped."""
    flight = _SingleFlight()
    loop = asyncio.get_running_loop()
    taking = loop.run_in_executor(None, flight.__enter__)
    try:
        return await asyncio.shield(taking)
    except asyncio.CancelledError:
        def _release(done: asyncio.Future) -> None:
            if done.cancelled() or done.exception() is not None:
                return
            loop.run_in_executor(None, flight.__exit__, None, None, None)

        taking.add_done_callback(_release)
        raise


async def run_registry_embedding_maintenance() -> dict[str, Any]:
    """Build the configured provider and run one pass. Never raises."""
    global _LOCAL_LOCK
    from app.features.plan_generation.infrastructure import embedding_provider

    try:
        provider = embedding_provider.build_embedding_provider()
    except Exception as exc:  # noqa: BLE001 - a configuration gap is the operator's
        return _record({"state": "degraded", "reason": f"provider_unavailable:{type(exc).__name__}",
                        "embedding_model": None, "alert": True})
    if _LOCAL_LOCK is None:
        _LOCAL_LOCK = asyncio.Lock()
    async with _LOCAL_LOCK:
        try:
            flight = await _take_flight()
        except Exception as exc:  # noqa: BLE001
            return _record({"state": "degraded", "reason": f"lock_failed:{type(exc).__name__}",
                            "embedding_model": provider.model, "alert": _paid_calls_open()})
        try:
            if not flight.acquired:
                return await _note_lock_held(provider.model)
            from app.db.database import SessionLocal
            from app.features.plan_generation.infrastructure.registry_search_document import (
                SqlRegistryRowSource,
            )
            from app.features.plan_generation.infrastructure.registry_vector_store import (
                RegistryVectorStore,
            )

            db = SessionLocal()
            try:
                return await maintain_registry_embeddings(
                    rows=SqlRegistryRowSource(db), store=RegistryVectorStore(), provider=provider
                )
            finally:
                db.close()
        finally:
            await asyncio.to_thread(flight.__exit__, None, None, None)
