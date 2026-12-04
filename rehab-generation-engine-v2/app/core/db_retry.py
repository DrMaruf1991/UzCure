"""Retry a transaction that PostgreSQL aborted to break a deadlock.

The application had ZERO handling for SQLSTATE 40P01 anywhere -- a grep for the
code, for `DeadlockDetected` and for "deadlock" returned one unrelated comment.
That is not a theoretical gap in a system where several workers write plans,
phases, exercises, medications and tasks for overlapping patients at the same
time: PostgreSQL resolves a deadlock by choosing a victim and aborting it, and
an unhandled victim surfaced to the doctor as a failed approval on work that was
completely valid and would have succeeded on a second attempt milliseconds
later.

Retrying is only safe because the aborted transaction persisted NOTHING -- that
is what "aborted" means -- and because the callers wrapped here roll back and
re-run the whole unit rather than resuming a partial one. Do not reach for this
to paper over a half-applied write; it is correct for an all-or-nothing
transaction and wrong for anything else.

40001 (serialization_failure) is included for the same reason: under REPEATABLE
READ or SERIALIZABLE, PostgreSQL aborts the loser of a write conflict and the
documented remedy is to retry the transaction whole.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from typing import Awaitable, Callable, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")

# deadlock_detected, serialization_failure.
_RETRYABLE_SQLSTATES = frozenset({"40P01", "40001"})
_MAX_ATTEMPTS = 3
_BASE_SLEEP_S = 0.05


def is_deadlock(exc: BaseException) -> bool:
    """True when PostgreSQL aborted this transaction and a retry is correct.

    Reads the SQLSTATE, not the message: the wording is localised by the
    server's lc_messages, so matching on English text fails on exactly the
    deployments most likely to be under load. The text check stays only as a
    fallback for drivers that do not surface a code.
    """
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        for attr in ("pgcode", "sqlstate"):
            code = getattr(current, attr, None)
            if code and str(code).upper() in _RETRYABLE_SQLSTATES:
                return True
        orig = getattr(current, "orig", None)
        if orig is not None and id(orig) not in seen:
            current = orig
            continue
        current = current.__cause__ or current.__context__
    text = str(exc).lower()
    return "deadlock detected" in text or "could not serialize access" in text


def retry_on_deadlock(
    operation: Callable[[], T],
    *,
    label: str,
    attempts: int = _MAX_ATTEMPTS,
    on_retry: Callable[[], None] | None = None,
) -> T:
    """Run *operation*, retrying only a deadlock/serialization abort.

    `on_retry` is the caller's chance to reset session state (a rollback)
    between attempts. Every other exception propagates untouched on the first
    occurrence -- a genuine constraint violation must not be retried into
    looking like a flake.
    """
    last: BaseException | None = None
    for attempt in range(1, max(1, attempts) + 1):
        try:
            return operation()
        except BaseException as exc:  # noqa: BLE001 - re-raised below
            if not is_deadlock(exc) or attempt >= attempts:
                raise
            last = exc
            logger.warning("db_deadlock_retry op=%s attempt=%d/%d", label, attempt, attempts)
            if on_retry is not None:
                on_retry()
            # Jittered, so two transactions that deadlocked each other do not
            # line up again and deadlock a second time in the same pattern.
            time.sleep(_BASE_SLEEP_S * attempt * (1.0 + random.random()))
    raise last  # pragma: no cover - loop always returns or raises


# PostgreSQL could not be reached or refused a new connection: connection
# exception (class 08), too_many_connections (53300, what production's
# "remaining connection slots are reserved" raises) and the shutdown and
# startup states (57P01-57P03). A statement PostgreSQL answered and refused is
# never an outage.
_OUTAGE_SQLSTATE_CLASSES = ("08",)
_OUTAGE_SQLSTATES = frozenset({"53300", "57P01", "57P02", "57P03"})
# A-DUR-9's bound for a transient database failure: about a minute, measured on
# the clock. The delays alone sum to 60.5 s, but against a dead host every
# attempt also spends the connect timeout (10 s, database.py), which made nine
# attempts about 150 s. So no attempt starts later than _OUTAGE_BUDGET_S after
# the first. The 4.5 s past the delays is for the attempts themselves: a 53300
# refusal arrives after a TLS and SCRAM handshake, and a hop can queue in the
# executor, so the ninth attempt still runs when the first eight took up to
# 4.5 s between them. A dead host gets five attempts either way, ~57.5 s.
_OUTAGE_DELAYS_S: tuple[float, ...] = (0.5, 1.0, 2.0, 4.0, 8.0, 15.0, 15.0, 15.0)
_OUTAGE_BUDGET_S = 65.0


def is_db_outage(exc: BaseException) -> bool:
    """True when the database was unreachable, not when it refused the statement.

    THE ONE DEFINITION (OM-15, DA-7). A pool checkout that timed out
    (`sqlalchemy.exc.TimeoutError`, "QueuePool limit ... reached") and a
    pooled connection found dead (`DisconnectionError`) never reached
    PostgreSQL: for this process the database is unreachable. This function
    did not know them while the worker's `_db_unreachable` did, so the paid
    answer's ledger write was tried once under pool exhaustion (the row stayed
    `pending`, read later as a possibly billed dispatch) and the failure
    reached the doctor as CANDIDATE_TECHNICAL_FAILURE instead of
    DATABASE_UNAVAILABLE.
    """
    from sqlalchemy.exc import DBAPIError, DisconnectionError, InterfaceError, OperationalError
    from sqlalchemy.exc import TimeoutError as PoolTimeout

    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, (PoolTimeout, DisconnectionError)):
            return True
        if isinstance(current, DBAPIError) and current.connection_invalidated:
            return True
        code = getattr(current, "pgcode", None) or getattr(current, "sqlstate", None)
        if code:
            code = str(code).upper()
            return code[:2] in _OUTAGE_SQLSTATE_CLASSES or code in _OUTAGE_SQLSTATES
        orig = getattr(current, "orig", None)
        if orig is not None and id(orig) not in seen:
            if isinstance(current, (OperationalError, InterfaceError)) and not (
                getattr(orig, "pgcode", None) or getattr(orig, "sqlstate", None)
            ):
                # The driver failed before PostgreSQL answered. No SQLSTATE
                # means no server: refused, reset or timed-out connections.
                return True
            current = orig
            continue
        current = current.__cause__ or current.__context__
    return False


async def retry_db_outage(operation: Callable[[], Awaitable[T]], *, label: str) -> T:
    """Await *operation*, retrying it while the database is unreachable.

    For all-or-nothing units only, like retry_on_deadlock above: each caller
    re-runs a whole transaction on a fresh or rolled-back session. It waits on
    the event loop between attempts, so a long outage holds no executor thread.
    """
    started = time.monotonic()
    for delay in (*_OUTAGE_DELAYS_S, None):
        try:
            return await operation()
        except Exception as exc:  # noqa: BLE001 - re-raised below
            if (
                delay is None
                or not is_db_outage(exc)
                or time.monotonic() - started + delay > _OUTAGE_BUDGET_S
            ):
                raise
            logger.warning("db_outage_retry op=%s delay_s=%s", label, delay)
            await asyncio.sleep(delay)
    raise AssertionError("unreachable")  # pragma: no cover
