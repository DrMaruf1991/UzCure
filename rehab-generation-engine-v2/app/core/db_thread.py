"""
MED-03 FIX: Thread-safe execution of sync SQLAlchemy operations in async endpoints.

When an async endpoint must mix sync DB calls with await calls,
wrap the sync block in db_in_thread() to prevent event loop blocking.

Usage:
    from app.core.db_thread import db_in_thread

    async def my_endpoint(db: Session = Depends(get_db)):
        # Sync DB work runs in thread pool — doesn't block event loop
        result = await db_in_thread(lambda: db.query(Model).filter(...).first())

        # Async work runs normally
        await send_notification(...)
"""

import asyncio
import contextvars
import functools
from concurrent.futures import Executor, ThreadPoolExecutor
from typing import Awaitable, Callable, TypeVar

from sqlalchemy.orm import Session

T = TypeVar("T")

# Scheduled jobs do their database work on threads of their own (P2-T18). On
# the loop's default executor it would queue with, and hold up, request-path
# hops, job heartbeats and the dispatcher poll.
#
# What bounds the scheduler's connections: 4 at most (the pool); the threads
# normally bound it to 2 plus the locks.
# - The pool. Sessions opened in the scheduler's context use an engine of their
#   own (app.db.database.scheduler_engine): SCHEDULER_DB_THREADS + 2 connections
#   with no overflow. The +2 are the leader lock's, held for the process's
#   life, and the audit chainer's DistributedLock's, held beside its thread's
#   hop while it chains (distributed_lock.py, try_lock).
# - The threads, inside it. Every hop a job makes ends its transaction inside
#   the hop (db_in_thread_released), so a job's session holds a connection only
#   while a thread runs its hop, however many jobs a tick starts (nine every
#   five minutes). LLM-usage writes (llm_router._record_subtask_usage) are hops
#   too, through db_in_thread.
# Beyond "normally": a hop that raises keeps its transaction until the job's
# rollback or close hop, and a helper that opens its own session inside a hop
# already holding one (the exercise registry's TTL reload) takes a second. Then
# a hop that finds the pool full waits for a free connection (up to
# pool_timeout, 30 s); nothing exceeds the pool.
# One thread would let a long plain-def job, such as task generation, hold it
# while the five-minute jobs overran their next fire time and APScheduler
# skipped them. The run ledger records those runs as "skipped".
SCHEDULER_DB_THREADS = 2
SCHEDULER_DB_EXECUTOR = ThreadPoolExecutor(
    max_workers=SCHEDULER_DB_THREADS, thread_name_prefix="scheduler-db"
)

# The executor db_in_thread uses; None is the loop's default. The scheduler
# starts with SCHEDULER_DB_EXECUTOR set here, and every job inherits that
# context, so each hop a job makes, however deep, lands on the scheduler's
# threads (background_scheduler.start_on_scheduler_threads).
hop_executor: contextvars.ContextVar[Executor | None] = contextvars.ContextVar(
    "hop_executor", default=None
)


async def db_in_thread(func: Callable[[], T]) -> T:
    """Run a sync DB operation in the thread pool executor (see hop_executor).

    This prevents synchronous SQLAlchemy calls from blocking the asyncio
    event loop when used inside async def endpoints that also need await.

    Args:
        func: Zero-argument callable containing sync DB operations.
              Use a lambda or functools.partial to capture arguments.

    Returns:
        Whatever the callable returns.

    Example:
        patient = await db_in_thread(
            lambda: db.query(Patient).filter(Patient.id == pid).first()
        )
    """
    # CARRY THE CALLER'S CONTEXT INTO THE THREAD.
    #
    # `run_in_executor` does NOT copy contextvars (unlike asyncio.to_thread),
    # so every ContextVar read inside `func` saw its default. That silently
    # emptied the generation call ledger's context: `_record_generation_usage`
    # runs through this helper, so `llm_usage_logs.job_id` was written NULL on
    # every row even after v1099 added the column — per-job cost could not be
    # reconciled at all (audit H2). Copying the context makes any ContextVar
    # the caller set visible to the DB work it delegates, which is what every
    # caller here already assumes.
    loop = asyncio.get_running_loop()
    ctx = contextvars.copy_context()
    return await loop.run_in_executor(hop_executor.get(), lambda: ctx.run(func))


async def db_in_thread_released(db: Session, work: Callable[[], T]) -> T:
    """``work()`` in the thread pool, then ``db.commit()`` in the same hop.

    For a session that lives across hops, as a scheduled job's does: the hop
    ends its transaction, so the session holds no pooled connection while the
    job awaits anything else, its next hop included (that one may wait in the
    executor's queue behind every other job's). Committing a read commits
    nothing; the session's ``expire_on_commit=False`` keeps what it loaded.
    """

    def run() -> T:
        result = work()
        db.commit()
        return result

    return await db_in_thread(run)


def off_the_loop(job: Callable[..., T]) -> Callable[..., Awaitable[T]]:
    """Run a plain-def scheduled job in a thread, through db_in_thread.

    AsyncIOScheduler would run a plain def on the loop's default executor;
    this sends it where the job's other database work goes. Callers still
    await it, as they did when the job was a coroutine.
    """

    @functools.wraps(job)
    async def run(*args, **kwargs):
        return await db_in_thread(functools.partial(job, *args, **kwargs))

    return run


async def db_in_fresh_session(
    session_factory: Callable[[], Session], work: Callable[[Session], T]
) -> T:
    """Run ``work(session)`` in the thread pool on a session of its own, closed
    before this returns.

    For handlers that live for minutes (websockets): a session opened per
    database interaction never holds a pooled connection, or an open
    transaction, while the handler waits on its client. Return plain values or
    fully loaded rows; the session is gone when the caller reads them.
    """

    def _run() -> T:
        session = session_factory()
        try:
            return work(session)
        finally:
            session.close()

    return await db_in_thread(_run)
