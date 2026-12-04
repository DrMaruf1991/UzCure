"""One gate for paid LLM calls made by scheduled (background) jobs.

Owner decision 2026-10-09 (Fable F-11): the host's background LLM cron jobs (board prep,
patient-education cards, clinical-case generation and translation, micro-learning; all through
app/services/llm_router.py, llm_usage_logs endpoint='subtask') spent about $3.66 per 7 days on
staging outside the spend guard. They are switched off per environment by
SCHEDULED_LLM_JOBS_ENABLED (default true, so an environment that does not set it behaves exactly
as before).

The gate is enforced where the paid request is made, not per job:
  * every job the background scheduler runs executes inside `scheduled_job(job_id)` (the
    scheduler's own add_job wraps the callable, so a new job cannot be added unmarked);
  * llm_router refuses every provider request made under that marker while the setting is
    false, BEFORE the usage ledger reserves a row, so nothing is sent and nothing is billed;
  * the refusal is `ScheduledLLMCallRefused`, a BaseException like asyncio.CancelledError:
    a job's own `except Exception` (per patient, per doctor) cannot turn it into one error log
    per item; it unwinds to the scheduler's wrapper, which reports the run as skipped.
A request-path LLM call carries no marker and is never affected. Non-LLM jobs never reach the
gate and keep running.

The setting is read from the process environment at call time (compose env_file / app.env and
the config module's load_dotenv both populate it), so a change needs no code and tests can set
it. app/core/config.py is engine-owned (the overlay replaces the host copy at assembly), which is
why the value is read here rather than added to Settings.
"""
from __future__ import annotations

import contextlib
import contextvars
import functools
import inspect
import logging
import os
from typing import Any, Callable, Iterator

logger = logging.getLogger(__name__)

SETTING = "SCHEDULED_LLM_JOBS_ENABLED"
_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"0", "false", "no", "off"})

# The id of the scheduled job this code runs under, or None on a request path.
_SCHEDULED_JOB: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "scheduled_llm_gate_job", default=None
)


class _Skipped:
    """The return value of a scheduled run whose paid LLM call the gate refused."""

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "SKIPPED_SCHEDULED_LLM"


SKIPPED = _Skipped()


class ScheduledLLMCallRefused(BaseException):
    """A paid LLM request from a scheduled job while SCHEDULED_LLM_JOBS_ENABLED is false.

    A BaseException on purpose (see the module docstring): it must reach the scheduler's
    wrapper through a job's broad `except Exception`.
    """

    def __init__(self, job_id: str, purpose: str):
        self.job_id = job_id
        self.purpose = purpose
        super().__init__(
            f"{SETTING}=false: scheduled job {job_id!r} may not make a paid LLM request ({purpose}); "
            "nothing was sent or billed"
        )


def scheduled_llm_jobs_enabled() -> bool:
    """The setting, read now. Unset or empty: true (unchanged behaviour). Unreadable: false."""
    raw = os.environ.get(SETTING)
    if raw is None or not raw.strip():
        return True
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    # A spend switch that cannot be read is closed, and says so.
    logger.error("[LLM-GATE] %s=%r is not a boolean; scheduled LLM calls are refused", SETTING, raw)
    return False


def current_scheduled_job() -> str | None:
    return _SCHEDULED_JOB.get()


@contextlib.contextmanager
def scheduled_job(job_id: str) -> Iterator[None]:
    """Mark the code inside (and every task/thread context copied from it) as scheduled job work."""
    token = _SCHEDULED_JOB.set(job_id or "unnamed-job")
    try:
        yield
    finally:
        _SCHEDULED_JOB.reset(token)


def refuse_scheduled_llm_call(purpose: str) -> None:
    """Called immediately before a paid LLM request is reserved and sent."""
    job_id = _SCHEDULED_JOB.get()
    if job_id is not None and not scheduled_llm_jobs_enabled():
        raise ScheduledLLMCallRefused(job_id, purpose)


def _report_skip(job_id: str, refusal: ScheduledLLMCallRefused, on_skip=None) -> Any:
    logger.info("[CRON] job SKIPPED job=%s: %s", job_id, refusal)
    return SKIPPED if on_skip is None else on_skip(job_id, refusal)


def mark_scheduled_job(
    func: Callable[..., Any],
    *,
    job_id: str | None,
    on_skip: Callable[[str, ScheduledLLMCallRefused], Any] | None = None,
) -> Callable[..., Any]:
    """The callable a background trigger runs: `func` inside `scheduled_job(job_id)`.

    Two triggers run background jobs: the in-process scheduler (MarkedScheduler) and the external
    cron caller (the X-Cron-Secret routes of app/api/endpoints/scheduler.py). Both mark through here.
    A refused run returns `on_skip(job_id, refusal)` when given (an HTTP route answers with it),
    else SKIPPED (the scheduler's run ledger records "skipped").

    A coroutine function stays a coroutine function (AsyncIOScheduler runs it as a task on the
    loop); a plain function stays plain (run on an executor thread, where the marker is set in
    that thread's context and reset before the thread is reused).
    """
    if getattr(func, "__scheduled_llm_gate__", None) is not None:
        return func
    name = job_id or getattr(func, "__qualname__", repr(func))

    if inspect.iscoroutinefunction(func):
        @functools.wraps(func)
        async def run_async(*args, **kwargs):
            with scheduled_job(name):
                try:
                    return await func(*args, **kwargs)
                except ScheduledLLMCallRefused as refusal:
                    return _report_skip(name, refusal, on_skip)

        wrapped: Callable[..., Any] = run_async
    else:
        @functools.wraps(func)
        def run_sync(*args, **kwargs):
            with scheduled_job(name):
                try:
                    return func(*args, **kwargs)
                except ScheduledLLMCallRefused as refusal:
                    return _report_skip(name, refusal, on_skip)

        wrapped = run_sync
    wrapped.__scheduled_llm_gate__ = name  # type: ignore[attr-defined]
    return wrapped
