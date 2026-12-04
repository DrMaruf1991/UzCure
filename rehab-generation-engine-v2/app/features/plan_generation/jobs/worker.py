"""Database-backed async worker for plan generation.

The database row is the queue and source of truth. A lightweight dispatcher
polls durable queued rows; API scheduling only wakes that dispatcher. Atomic
queued-to-running claims make this safe across processes and restart recovery.

Each job opens its own short-lived DB session so the parent request session
is free to close after the 202.
"""

from __future__ import annotations

import asyncio
import logging
import re
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Any, NamedTuple

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.database import SessionLocal
from app.db.rls_session import (
    reset_current_clinic,
    set_current_clinic,
)
from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.application.ports import GenerationOutcome, JobRepo
from app.features.plan_generation.domain import (
    ClinicalContextNeedsInput,
    DomainError,
    GeneratePlanCommand,
    LedgerWriteError,
    PlanLanguage,
)
from app.features.plan_generation.domain.errors import LLMUpstreamError, PatientNotFound
from app.core.db_retry import is_db_outage, retry_db_outage
from app.core.db_thread import db_in_thread
from app.features.plan_generation.infrastructure.llm_factory import (
    active_primary_model,
    build_llm_provider,
)
from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo
from app.features.plan_generation.infrastructure.evidence_retriever import (
    build_evidence_retriever,
)
from app.features.plan_generation.infrastructure.call_recorder import ClaimNotCurrentError
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo, claim_is_current
from app.features.plan_generation.infrastructure.language_check import (
    expected_script,
    foreign_prose_words,
    observed_script,
    script_mismatch_paths,
    mixed_script_words,
    walk_prose_fields,
)
from app.features.plan_generation.infrastructure.ledger_writer import build_ledger_entry
from app.features.plan_generation.jobs.failure_audit import audit_failure
from app.features.plan_generation.jobs.identity import (
    HEARTBEAT_INTERVAL_SECONDS,
    get_worker_id,
)
from app.features.plan_generation.settings import get_plan_v2_settings, timeout_profile_for
from app.services.monitoring import log_llm_usage

from app.core.uzbek_orthography import normalise_uzbek_latin_tree

logger = logging.getLogger(__name__)


def _provider_for_model(model: str) -> str:
    """Map a model id to its provider tag for `llm_usage_logs.provider`.

    Kept deliberately prefix-based (not a lookup table) so a new model variant
    never lands in the wrong provider bucket or crashes the usage-log write.
    """
    m = (model or "").lower()
    if m.startswith("claude"):
        return "anthropic"
    # DeepSeek was missing, so every deepseek call landed in "unknown" and its
    # spend could not be attributed to a vendor at all — verified in production:
    # llm_usage_logs carries a deepseek-chat row under provider="unknown".
    # Checked BEFORE the openai branch because DeepSeek is served over an
    # OpenAI-compatible client and must not be mistaken for it.
    if m.startswith("deepseek"):
        return "deepseek"
    if m.startswith("gpt") or m.startswith("o1") or m.startswith("o3"):
        return "openai"
    if m.startswith("gemini"):
        return "gemini"
    return "unknown"


def _record_generation_usage(
    db: Any,
    doctor_id: Any,
    patient_id: Any,
    clinic_id: Any,
    totals: dict[str, Any],
    *,
    success: bool,
) -> None:
    """Persist one canonical usage row per physical LLM dispatch.

    A generation is a routed sequence, not one model call. Collapsing the
    sequence into one row assigned every token and dollar to the first model,
    corrupting model-level cost and latency governance. Aggregates belong on
    the generation result; ``llm_usage_logs`` is the per-call source of truth.

    Each write remains best-effort so telemetry cannot change clinical job
    state. One bad write is isolated and does not prevent later call rows from
    being attempted.
    """
    entries = list(totals.get("call_entries") or [])
    _ctx = call_ledger.current() or {}
    if isinstance(db, Session) and _ctx.get("job_id"):
        try:
            current = claim_is_current(db, job_id=_ctx["job_id"], statuses=None)
        except Exception:  # noqa: BLE001 - best-effort, like every write below
            # Raising would skip record_usage and the canonical replay in the
            # worker's finally, and the replay rebuilds these rows from the
            # call ledger. So a failed read writes no rows and raises nothing.
            logger.warning(
                "plan_v2_usage_claim_read_failed job_id=%s", _ctx["job_id"], exc_info=True
            )
            current = None
        if not current:
            # A displaced claim writes no usage rows; the claim that owns the
            # job reconciles every physical call from the call ledger (A-DUR-10).
            try:
                db.rollback()
            except Exception:  # noqa: BLE001
                pass
            if current is False:
                logger.warning("plan_v2_usage_write_fenced_out job_id=%s", _ctx["job_id"])
            return
    for entry in entries:
        if not entry.get("physical_call", True):
            continue
        try:
            model = str(entry.get("model") or "")
            log_llm_usage(
                db=db,
                provider=_provider_for_model(model),
                model=model,
                usage_basis=entry.get("usage_basis"),
                input_tokens=(
                    int(entry["input_tokens"]) if entry.get("input_tokens") is not None else None
                ),
                output_tokens=(
                    int(entry["output_tokens"]) if entry.get("output_tokens") is not None else None
                ),
                latency_ms=int(entry.get("latency_ms") or 0),
                estimated_cost_usd=(
                    float(entry["estimated_cost_usd"])
                    if entry.get("estimated_cost_usd") is not None
                    else None
                ),
                # Per-call success is independent of a later job failure or
                # whether the best-effort pending-row insert succeeded.
                success=not entry.get("aborted", False),
                # Joinable to the generation that paid for it (v1099). Every
                # usage row used to be written without a job id (audit C-C5).
                job_id=_ctx.get("job_id"),
                attempt_no=_ctx.get("attempt_no"),
                stage=str(entry.get("generation_stage") or "")[:40] or None,
                outcome=(str(entry.get("outcome"))[:16] if entry.get("aborted") else "completed"),
                user_id=doctor_id,
                patient_id=patient_id,
                # Spend was attributable to a provider and nothing else: the
                # column existed (migration v942) but the model never declared
                # it, so every row was written with clinic_id NULL. One clinic
                # could exhaust a shared credit pool and no query could show it.
                clinic_id=clinic_id,
                endpoint="plan_v2",
                physical_call_id=entry.get("physical_call_id"),
            )
        except Exception:
            logger.error(
                "plan_v2_usage_call_log_failed model=%s success=%s causes=%s",
                entry.get("model") or "unknown",
                success,
                _cause_chain(sys.exc_info()[1]),
            )


def _record_failed_usage(
    db: Any, doctor_id: Any, patient_id: Any, clinic_id: Any, totals: dict[str, Any]
) -> None:
    """Persist the spend of a generation that FAILED.

    `_record_plan_usage` above can only run on success — it reads an outcome, and
    a failed generation has none. So every token a failing generation burned was
    billed by the provider and reported as zero by this platform.

    Measured live 2026-07-27: a 6-run DeepSeek series produced 4 successes and 2
    failures; `llm_usage_logs` held exactly 4 rows for the window. One of the
    unrecorded failures ran 456 s and issued several ceiling-sized calls.

    Cost that spikes exactly when generation goes wrong, reported as nothing, is
    the worst shape a cost leak can take — the 24h cost-alert job cannot fire on
    spend it never sees. The row is written with success=False so dashboards can
    separate productive spend from waste rather than merely totalling more.

    `totals` is passed IN, never read here. This runs in the default thread-pool
    executor via `db_in_thread`, and `loop.run_in_executor` does NOT propagate
    contextvars — so reading the task-scoped ledger from inside the thread saw an
    empty one and returned before writing anything. Caught live 2026-07-27: the
    first deploy of this fix logged zero rows for three real failures. Resolving
    the ledger in the async caller is what makes the write actually happen.
    """
    try:
        if not totals.get(
            "physical_calls", totals.get("calls", 0) + totals.get("aborted_calls", 0)
        ):
            return  # nothing reached the provider; a zero row would be noise
        _record_generation_usage(db, doctor_id, patient_id, clinic_id, totals, success=False)
        logger.warning(
            "plan_v2_failed_spend calls=%s out_tokens=%s cost=%.4f model=%s",
            totals.get("physical_calls", totals["calls"]),
            totals["output_tokens"],
            totals["estimated_cost_usd"],
            totals["model"],
        )
    except Exception:
        logger.error("plan_v2_failed_usage_log_failed causes=%s", _cause_chain(sys.exc_info()[1]))


def _cause_chain(exc: BaseException | None, *, limit: int = 5) -> str:
    """Ordinary diagnostics retain structure, never arbitrary exception prose."""
    import json

    try:
        from app.features.plan_generation.application.technical_failure import (
            technical_failure_summary,
        )

        causes = technical_failure_summary(exc)["causes"][:limit]
    except Exception:
        # Even a missing classifier/runtime dependency must remain alertable.
        causes = [{"error_type": type(exc).__name__, "status": None, "code": None}]
    return json.dumps(causes, separators=(",", ":"))


def _encrypted_cause_chain(exc: BaseException | None, *, limit: int = 5) -> str:
    """Bounded raw causes for EncryptedJSON only; never logs/plain columns."""
    parts: list[str] = []
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and len(parts) < limit and id(cur) not in seen:
        seen.add(id(cur))
        # A strict 240 characters a link: widening it could persist provider
        # echoes of sensitive input.
        parts.append(f"{type(cur).__name__}: {str(cur)[:240]}")
        cur = cur.__cause__ or cur.__context__
    return " <- ".join(parts)


def _forensic_trace(exc: BaseException | None, *, limit: int = 8) -> dict[str, Any] | None:
    """Recover an encrypted operator artifact from a wrapped failure chain."""
    seen: set[int] = set()
    cur = exc
    traversed = 0
    while cur is not None and traversed < limit and id(cur) not in seen:
        seen.add(id(cur))
        trace = getattr(cur, "forensic_trace", None)
        if isinstance(trace, dict) and trace:
            return trace
        cur = cur.__cause__ or cur.__context__
        traversed += 1
    return None


def schedule_job(job_id: str, command_payload: dict[str, Any]) -> None:
    """Wake the durable queue dispatcher; never rely on the caller's payload."""
    del job_id, command_payload
    start_job_dispatcher()
    _DISPATCH_WAKE.set()


# Live job tasks owned by this process. Read by the shutdown drain.
_INFLIGHT_TASKS: set[asyncio.Task] = set()
# job_id -> task, for cancelling a specific generation immediately. The set
# above is for the shutdown drain, which does not care which job is which.
_TASK_BY_JOB: dict[str, asyncio.Task] = {}
_DISPATCHED_IDS: set[str] = set()
# The dispatched jobs that can only be a draft (QueuedJob.draft_only). They make
# no paid call, so they hold neither a process slot nor a clinic's share.
_DRAFT_ONLY_IDS: set[str] = set()
# job_id -> who cancelled its run (cancelled_by_request, shutdown_drain,
# ownership_lost, row_not_running), read once by the run's cancel log.
_CANCEL_REASON: dict[str, str] = {}
# job_id -> that run's generation deadline on this process's monotonic clock,
# once the run has read it. The shutdown drain waits for each run up to its own
# deadline (register RC-1).
_GENERATION_DEADLINE_BY_JOB: dict[str, float] = {}
# How many generations each clinic holds in THIS process. Kept beside
# `_INFLIGHT_TASKS` because that ceiling has no tenant term, so one clinic could
# occupy every slot; this is what `_max_inflight_per_clinic()` is compared to.
_INFLIGHT_BY_CLINIC: dict[int, int] = {}
# clinic_id -> when this clinic was first deferred in the current throttle
# episode, and when that was last logged. A quota that binds invisibly is
# indistinguishable from a slow provider, and the whole point of bounding a
# tenant is that an operator can see which tenant is bounded and for how long.
_CLINIC_THROTTLED_SINCE: dict[int, float] = {}
_CLINIC_THROTTLE_LOGGED_AT: dict[int, float] = {}
_CLINIC_THROTTLE_LOG_INTERVAL_S = 30.0
_DISPATCHER_TASK: asyncio.Task | None = None
_DISPATCH_WAKE = asyncio.Event()
_SWEEP_TASK: asyncio.Task | None = None
# The registry embedding maintenance (SILENT-1): keeps stored registry vectors
# current so meaning-based retrieval is not silently partial or absent.
_EMBEDDING_TASK: asyncio.Task | None = None
_REGISTRY_WARM_TASK: asyncio.Task | None = None
# The idle poll, now the FALLBACK. Enqueue (schedule_job) and every finished
# generation wake the loop at once in this process; a job queued by ANOTHER
# process wakes it through PostgreSQL LISTEN/NOTIFY (queue_wake, alembic v1183,
# RC-8). The poll still bounds the wait when that listener is down, and a claim
# it makes is logged as plan_job_claimed_by_idle_poll.
_IDLE_POLL_SECONDS = 5.0
_NEXT_EXPIRY_POLL: float | None = None
# Whether the pass now running began because the idle poll timed out (no wake).
_WOKEN_BY_POLL = False

# When THIS process last failed to reach the database (monotonic), or None.
# A heartbeat that went stale while the database was unreachable proves nothing
# about its worker: nobody could beat. An outage longer than the staleness
# window made the sweep re-queue live jobs, which then ran twice (review F6).
#
# A fresh process starts as if it had just failed. It has not seen the database
# reachable for a window, so it cannot tell a crash orphan from a live job whose
# owner could not beat through an outage it did not witness; one that booted as
# the database came back re-queued them, or failed them at MAX_ATTEMPTS. Its
# sweep adopts real orphans one window after boot instead.
_LAST_DB_FAILURE_AT: float | None = time.monotonic()


async def _close_off_loop(session: Any) -> None:
    """Close a session in the executor, never on the event loop (UA-4).

    `Session.close()` returns its connection to the pool, which rolls the
    connection back: a network round trip, and under a hung database a wait
    of up to the connect timeout -- every request and every other generation
    in the process stalled behind it.
    """
    try:
        await db_in_thread(session.close)
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 - a failed close loses nothing
        logger.warning("plan_job_session_close_failed", exc_info=True)


# The queue poll's bound. Module level so its tests can name it.
_QUEUE_POLL_TIMEOUT_SECONDS = 15.0


def _db_unreachable(exc: BaseException) -> bool:
    """Evidence the database could not be reached, not that it refused a statement:
    a connection-class failure (is_db_outage), a pool checkout that timed out,
    or a connection found dead. One definition: `is_db_outage` (OM-15, DA-7)."""
    return is_db_outage(exc)


def _note_db_failure(exc: BaseException | None = None) -> None:
    """Remember an outage. With no `exc`, the caller's own evidence: the queue
    poll, a single narrow query, timed out. An ordinary error (a bug, a bad row, schema drift) is
    never remembered: it would defer orphan recovery for as long as it lasts,
    in every process it reaches (review Important 1)."""
    global _LAST_DB_FAILURE_AT
    if exc is None or _db_unreachable(exc):
        _LAST_DB_FAILURE_AT = time.monotonic()


def _db_quiet_for_staleness_window() -> bool:
    """Whether the database has been reachable for a full staleness window."""
    from app.features.plan_generation.jobs.identity import HEARTBEAT_STALE_SECONDS

    return (
        _LAST_DB_FAILURE_AT is None
        or time.monotonic() - _LAST_DB_FAILURE_AT >= HEARTBEAT_STALE_SECONDS
    )


# job_id -> when the dispatcher may start it again, for a job whose task
# crashed. A crash before the claim leaves the row queued and first in the
# poll's order, so it took the last slot at every poll and the rows behind it
# never ran (P2-T3 re-review). It sits out one idle interval instead.
_CRASHED_UNTIL: dict[str, float] = {}
# Database-error crashes since the last `plan_job_dispatch_poll` line, which
# reports them. One traceback per staleness window: the row is re-dispatched
# every idle interval, and each used to log one. Its own clock, not the outage
# memory's, so a persistent error that is no outage is rate-limited too.
_DB_ERROR_CRASHES = 0
_LAST_CRASH_TRACEBACK_AT: float | None = None


def _log_task_crash(job_id: str, crashed: BaseException) -> None:
    global _DB_ERROR_CRASHES, _LAST_CRASH_TRACEBACK_AT
    if isinstance(crashed, SQLAlchemyError):
        from app.features.plan_generation.jobs.identity import HEARTBEAT_STALE_SECONDS

        _note_db_failure(crashed)
        _DB_ERROR_CRASHES += 1
        now = time.monotonic()
        if (
            _LAST_CRASH_TRACEBACK_AT is not None
            and now - _LAST_CRASH_TRACEBACK_AT < HEARTBEAT_STALE_SECONDS
        ):
            return
        _LAST_CRASH_TRACEBACK_AT = now
    logger.error("plan_job_task_crashed job_id=%s", job_id, exc_info=crashed)


# The dispatcher's pause after consecutive failed passes, and the least time
# between two of its outage tracebacks; each trace counts the failures since
# the last. A flat 1 s logged a traceback per failed poll through a whole
# outage and kept a server answering 53300 busy.
_DISPATCH_BACKOFF_S: tuple[float, ...] = (1.0, 2.0, 5.0, 10.0)
_DISPATCH_FAILURE_LOG_INTERVAL_S = 60.0


# The dispatcher's clock, back-off pause and idle wait, named so a test drives them on a virtual clock: its
# back-off and trace-interval policy is then measured exactly instead of through the host's scheduler.
_clock = time.monotonic
_pause = asyncio.sleep


async def _idle_wait() -> None:
    global _WOKEN_BY_POLL
    timeout = _IDLE_POLL_SECONDS
    if _NEXT_EXPIRY_POLL is not None:
        timeout = min(timeout, max(0.0, _NEXT_EXPIRY_POLL - _clock()))
    try:
        await asyncio.wait_for(_DISPATCH_WAKE.wait(), timeout=timeout)
        _WOKEN_BY_POLL = False
    except TimeoutError:
        _WOKEN_BY_POLL = True


# How often `_sweep_loop` re-runs the restart-recovery sweep.
#
# Recovery used to run at STARTUP ONLY (app/main.py:350 is its single caller).
# That covers a job whose PROCESS died, and nothing else: a job whose worker
# task died while the process lived on -- an unhandled error in the dispatcher,
# a task dropped on the floor, an owner that lost its claim -- keeps its
# `running` row with nothing running it until the next deploy. Nothing else
# sweeps: the read-path reaper that fired only when the OWNING doctor polled
# that one job is gone (P2-T8), so this sweep is the only recovery path.
_STUCK_SWEEP_INTERVAL_SECONDS = 10.0  # see identity.HEARTBEAT_STALE_SECONDS
# Rows the queue poll reads before dropping those still waiting out a backoff.
_QUEUE_POLL_WINDOW = 60

# A sweep that hangs must not hang the sweep loop. `_sweep_stuck_jobs` runs
# table scans and the approval repair against Postgres, and once blocked on a
# lock inside the dispatch loop, stopping dispatch with it. It has its own task
# now (`_sweep_loop`); this bound abandons a hung sweep so the next interval can
# run. The abandoned executor thread still finishes on its own.
_STUCK_SWEEP_TIMEOUT_SECONDS = 30.0

# Last time the poll reported what it saw (see _dispatcher_loop).
_LAST_DISPATCH_REPORT = 0.0


def start_job_dispatcher() -> None:
    """Start this process's dispatcher, its recovery sweep and the registry
    embedding maintenance (idempotent)."""
    from .presentation_refresh import start_presentation_refresh_worker
    start_presentation_refresh_worker()
    global _DISPATCHER_TASK, _SWEEP_TASK, _EMBEDDING_TASK
    if _DISPATCHER_TASK is None or _DISPATCHER_TASK.done():
        _DISPATCHER_TASK = asyncio.create_task(_dispatcher_loop())
        _start_cross_process_wake()
    if _SWEEP_TASK is None or _SWEEP_TASK.done():
        _SWEEP_TASK = asyncio.create_task(_sweep_loop())
    if _EMBEDDING_TASK is None or _EMBEDDING_TASK.done():
        _EMBEDDING_TASK = asyncio.create_task(_registry_embedding_loop())
    global _REGISTRY_WARM_TASK
    if _REGISTRY_WARM_TASK is None or _REGISTRY_WARM_TASK.done():
        _REGISTRY_WARM_TASK = asyncio.create_task(_warm_registry_rows())


async def _warm_registry_rows() -> None:
    """The offerable registry read once at start, before the first claim (candidate 41);
    never a reason for the dispatcher not to start."""
    from app.features.plan_generation.infrastructure.registry_search_document import warm_offerable_rows

    db = SessionLocal()
    try:
        await warm_offerable_rows(db)
    except Exception as exc:  # noqa: BLE001 - the first job then reads it itself
        logger.warning("registry_rows_warm_failed error=%s", type(exc).__name__)
    finally:
        try:
            db.close()
        except Exception:  # noqa: BLE001
            pass


def _start_cross_process_wake() -> None:
    """LISTEN for jobs queued by other processes (RC-8); the idle poll covers its absence."""
    from app.features.plan_generation.jobs import queue_wake

    try:
        queue_wake.start(asyncio.get_running_loop(), _DISPATCH_WAKE)
    except Exception as exc:  # never stop the dispatcher over its wake
        logger.warning("plan_job_wake_listener_not_started error=%s", type(exc).__name__)


async def stop_job_dispatcher() -> None:
    """Stop the dispatcher and the sweep, so shutdown drains without new claims."""
    from app.features.plan_generation.jobs import queue_wake

    queue_wake.stop()
    from .presentation_refresh import stop_presentation_refresh_worker
    await stop_presentation_refresh_worker()
    loops = [task for task in (_DISPATCHER_TASK, _SWEEP_TASK, _EMBEDDING_TASK) if task is not None]
    for task in loops:
        task.cancel()
    await asyncio.gather(*loops, return_exceptions=True)


def _candidate_policy():
    """The versioned clinical policy the three layers are graded against.

    Loaded from controlled configuration, never built here: a bundle assembled
    in orchestration code is clinical policy no clinician signed. A build that
    supplies none is refused rather than given a default, because a default
    policy is an invented one.
    """
    from app.features.plan_generation.infrastructure.configured_policy import load_configured_policy

    return load_configured_policy()


# Why the last pass could not load the policy (an exception class), or None.
_POLICY_HOLD: str | None = None


# The signed policy the dispatcher pass loaded, per job it dispatched (HX F-G14).
# The pass loads and checks the bundle to decide that it may claim; the job it
# starts runs under that same bundle instead of parsing and verifying it again
# moments later in the same process, where the input cannot have changed
# (settings are cached per process). A job started any other way loads its own.
_POLICY_BY_JOB: dict[str, Any] = {}


def _policy_allows_claims() -> bool:
    """Whether this pass may claim: only while the signed policy loads (review I1)."""
    return _claim_policy() is not None


def _claim_policy():
    """The signed policy this pass may claim under, or None while none loads (review I1).

    The worker loads the policy after its claim, so a missing, mistyped or
    not-yet-effective bundle failed every queued and released job as
    UNEXPECTED_ERROR, which no retry admits. Held here, the jobs wait `queued`
    until the bundle is fixed. Logged once per change, by exception class only:
    some bundle errors quote bundle values.
    """
    global _POLICY_HOLD
    from app.features.plan_generation.infrastructure.configured_policy import (
        require_generation_policy,
    )

    try:
        bundle = require_generation_policy()
    except Exception as exc:  # any unloadable bundle holds, e.g. JSON that is not an object
        if _POLICY_HOLD != type(exc).__name__:
            _POLICY_HOLD = type(exc).__name__
            logger.error(
                "plan_job_dispatch_held reason=clinical_policy_unavailable error=%s",
                _POLICY_HOLD,
            )
        return None
    if _POLICY_HOLD is not None:
        _POLICY_HOLD = None
        logger.warning("plan_job_dispatch_resumed reason=clinical_policy_loaded")
    return bundle


# Why the last pass found the paid-request gate closed (the reason code), or None.
_GATE_HOLD: str | None = None


def _real_api_gate_allows_claims() -> bool:
    """Whether this pass may claim: only while a paid provider request is allowed.

    NEVER-FAIL e8 (owner 2026-10-04: configuration never refuses a generation).
    REAL_API_GATE refuses every real provider request outside a deployed
    ENVIRONMENT unless a run is declared (the owner's zero-waste rule). Checked
    only after the claim, a closed gate turned every job into an empty
    GENERATION_DRAFT_SERVICE_FAULT draft at the first call - the doctor's
    generation thrown away for a configuration that an operator corrects (an
    unset or mistyped ENVIRONMENT on a host, an undeclared local run). Held
    here, like an unloadable policy bundle (`_policy_allows_claims`), the queue
    waits untouched and runs once the gate opens; nothing is claimed or bought.
    A local run on fixtures sends nothing and is never held. The operator is
    alerted once per change; the reason is a code, never an environment value.
    """
    global _GATE_HOLD
    from app.core.config import get_settings
    from app.features.plan_generation.infrastructure import real_api_gate

    try:
        if getattr(get_settings(), "LLM_FIXTURE_MODE", False):
            return True
    except Exception:  # noqa: BLE001 - settings are the settings hold's (e12), not this one's
        return True
    try:
        real_api_gate.check("openai", "dispatch")
    except real_api_gate.RealApiGateClosed as exc:
        reason = getattr(exc, "reason", "closed")
        if _GATE_HOLD != reason:
            _GATE_HOLD = reason
            from app.features.plan_generation.application.operator_alert import operator_alert

            operator_alert("REAL_API_GATE_CLOSED", reason=reason)
        return False
    if _GATE_HOLD is not None:
        _GATE_HOLD = None
        logger.warning("plan_job_dispatch_resumed reason=real_api_gate_open")
    return True


def _patient_known_identifiers(db: Any, patient_id: Any, clinic_id: Any) -> tuple[str, ...]:
    """The names the patient record knows for this patient, for de-identification only.

    The case narrative can name the patient anywhere, labelled or not, in either
    script; the record is the one place that says what that name is
    (app.core.phi_deid, register DA-3). It also names the people around the
    patient (OM-103): the caregivers linked to this patient -- the spouse,
    child or parent a narrative writes about by name ("her son Rustam drives
    her") -- by their stored name and, once registered, their account name.
    Read in the job's clinic, held in memory for source preparation, never
    stored, checkpointed or dispatched. A person the record does not know is
    not found here (phi_deid states that residual).
    """
    if patient_id is None:
        return ()
    from app.models.caregiver import CaregiverLink
    from app.models.patient import Patient
    from app.models.user import User

    patient = (
        db.query(Patient)
        .filter(Patient.id == patient_id, Patient.clinic_id == clinic_id)
        .first()
    )
    if patient is None:
        return ()
    names = [patient.user.full_name if patient.user is not None else None]
    for link in db.query(CaregiverLink).filter(CaregiverLink.patient_id == patient.id).all():
        names.append(link.caregiver_name)
        if link.caregiver_user_id is not None:
            account = db.query(User).filter(User.id == link.caregiver_user_id).first()
            names.append(account.full_name if account is not None else None)
    seen: list[str] = []
    for name in names:
        name = str(name or "").strip()
        if name and name not in seen:
            seen.append(name)
    return tuple(seen)


# The structured fields the doctor submitted beside the narrative, as one
# citable source (ledger A02-F1). GeneratePlanRequestDTO validated sex and
# pregnancy, the job stored them, and no layer ever saw them: the case text and
# the citable sources were built from the narrative and the record snapshot
# alone. Structural labels and the submitted values only -- no clinical text,
# no rule about what they mean; the layers read them as the doctor's statement.
# One format, written and read in one module (patient_sex): the pipeline reads the
# submitted sex back from this source to compare it with the case (D1).
from app.features.plan_generation.application.patient_sex import (  # noqa: E402
    SUBMITTED_FIELDS_SOURCE,
    render_submitted_fields,
)


def _candidate_submitted_fields(cmd) -> str:
    return render_submitted_fields(getattr(cmd, "patient_gender", None), getattr(cmd, "is_pregnant", None))


class _CandidateInputs(NamedTuple):
    """What the worker hands the pipeline, built from ONE verification of the snapshot."""

    case_text: str
    source_ids: list[str]
    source_texts: dict[str, str]
    documents_not_attached: tuple[int, ...]


def _candidate_inputs(cmd, verified: list[dict[str, Any]] | None = None) -> _CandidateInputs:
    """The case, its citable sources and the documents left out, from one snapshot check.

    HX F-G14: the durable snapshot's owner, fingerprint and source mapping were
    verified seven times per job (`snapshot_sources` once per case text, source
    ids, source texts and documents-not-attached, twice inside each), on the same
    unchanged snapshot. It is verified once here and the result passed down.
    """
    if verified is None:
        verified = _verified_snapshot_sources(cmd)
    texts = _candidate_source_texts(cmd, verified)
    return _CandidateInputs(
        case_text=_candidate_case_text(cmd, verified),
        source_ids=list(texts),
        source_texts=texts,
        documents_not_attached=_documents_not_attached(cmd, verified),
    )


def _candidate_case_text(cmd, verified: list[dict[str, Any]] | None = None) -> str:
    """The case layer 1 reads: the submitted history plus the clinician's answers.

    A successor job created from the reconciliation form carries the doctor's
    addendum in `clinical_context_update`. The incumbent folds it into the
    case; the candidate branch passed the original history alone, so a hold
    could never converge. The addendum is labelled with its own source id,
    which `_candidate_source_ids` already supplies.
    """
    text = str(cmd.case_history_text or "")
    submitted = _candidate_submitted_fields(cmd)
    if submitted:
        text += (
            f"\n\n[source_id={SUBMITTED_FIELDS_SOURCE}] CLINICIAN-SUBMITTED FIELDS:\n"
            + submitted
        )
    for source in _candidate_snapshot_sources(cmd, verified):
        text += (
            f"\n\n[source_id={source['source_id']}] RECORDED SOURCE "
            f"(snapshot_captured_at={cmd.patient_context_snapshot['captured_at']}; "
            f"temporal_status={source['temporal_status']}):\n" + source["text"]
        )
    if getattr(cmd, "context_resolution_parent_job_id", None) and cmd.clinical_context_update:
        text = "\n\n".join(
            [
                text,
                "[source_id=clinical_context_update] CLINICIAN RECONCILIATION "
                f"(planning_timeframe={cmd.planning_timeframe!r}, "
                f"context_as_of={cmd.planning_context_as_of!r}, attested=True):\n"
                + str(cmd.clinical_context_update),
            ]
        )
    return text


def _candidate_source_ids(cmd, verified: list[dict[str, Any]] | None = None) -> list[str]:
    """The ids layer 1 may cite, which are the ones the server supplied.

    The case arrives as one narrative today, so it is one source. When the
    record supplies structured facts each carries its own id and this widens;
    what must never happen is a fact citing an id nobody supplied, which the
    deterministic gate refuses.
    """
    return list(_candidate_source_texts(cmd, verified))


def _candidate_source_texts(cmd, verified: list[dict[str, Any]] | None = None) -> dict[str, str]:
    """Exact text behind each narrative source actually supplied to intake.

    Reconciliation is its own source, not part of the original history for
    quote validation. Match the admission condition in `_candidate_case_text`:
    an update is attested here only on a successor job with a parent. Existing
    No citable ID exists without its exact text in this mapping.
    """
    texts = {"case_history": str(cmd.case_history_text or "")}
    submitted = _candidate_submitted_fields(cmd)
    if submitted:
        texts[SUBMITTED_FIELDS_SOURCE] = submitted
    if getattr(cmd, "context_resolution_parent_job_id", None) and cmd.clinical_context_update:
        texts["clinical_context_update"] = str(cmd.clinical_context_update)
    texts.update(
        {source["source_id"]: source["text"] for source in _candidate_snapshot_sources(cmd, verified)}
    )
    return texts


def _candidate_snapshot_sources(
    cmd, verified: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """The snapshot's sources, without an attached document whose text it lacks.

    NEVER-FAIL d31: an older job can carry an attachment id with no text in its
    durable snapshot. That document was raised as ClinicalDocumentUnavailable
    and failed the whole generation before any dispatch. It is now left out -
    never re-read, since the document may have changed after the episode was
    captured - and named to the doctor through `documents_not_attached`
    (`_unavailable_snapshot_documents`), like an attachment admission left out.

    `verified` is the snapshot's sources already checked by
    `_verified_snapshot_sources` for this command; without it they are checked here.
    """
    sources = verified if verified is not None else _verified_snapshot_sources(cmd)
    missing = {
        f"document:{document_id}" for document_id in _unavailable_snapshot_documents(cmd, sources)
    }
    return [source for source in sources if source["source_id"] not in missing]


def _verified_snapshot_sources(cmd) -> list[dict[str, Any]]:
    """The durable snapshot's sources, after its owner, fingerprint and mapping are verified."""
    from app.features.plan_generation.infrastructure.patient_context_snapshot import (
        snapshot_sources,
    )

    return snapshot_sources(
        getattr(cmd, "patient_context_snapshot", None),
        patient_id=cmd.patient_id,
        clinic_id=cmd.clinic_id,
        doctor_id=cmd.doctor_id,
    )


def _unavailable_snapshot_documents(
    cmd, verified: list[dict[str, Any]] | None = None
) -> list[int]:
    """Attached document ids whose text the job's snapshot does not hold (d31)."""
    from app.features.plan_generation.domain.source_documents import attached_document_ids

    sources = verified if verified is not None else _verified_snapshot_sources(cmd)
    available = {source["source_id"] for source in sources if source["text"].strip()}
    return [
        document_id
        for document_id in attached_document_ids(
            getattr(cmd, "document_id", None), getattr(cmd, "document_ids", None)
        )
        if f"document:{document_id}" not in available
    ]


def _documents_not_attached(cmd, verified: list[dict[str, Any]] | None = None) -> tuple[int, ...]:
    """Every attachment the plan was prepared without: those admission left
    out (d34) and those the snapshot holds no text for (d31). Ids only."""
    ids = [int(value) for value in getattr(cmd, "documents_not_attached", None) or ()]
    ids.extend(_unavailable_snapshot_documents(cmd, verified))
    return tuple(dict.fromkeys(ids))


def _remember_next_expiry_poll(db) -> None:
    """Wake at the next durable deadline without changing its admission clock.

    Only two timestamp aggregates are read. Already-expired rows were just
    settled (or are locked by another transaction); they do not cause a hot
    zero-delay loop. New enqueues still interrupt the wait through queue wake.
    """
    from datetime import timedelta
    from sqlalchemy import and_, case, func
    from app.features.plan_generation.application.dispatch_budget import generation_deadline_seconds
    from app.features.plan_generation.infrastructure.job_deadline import utc
    from app.models.plan_generation_job import PlanGenerationJob as Job

    global _NEXT_EXPIRY_POLL
    wall = datetime.now(timezone.utc)
    monotonic = _clock()
    span = timedelta(seconds=generation_deadline_seconds())
    explicit, legacy = db.query(
        func.min(case((Job.generation_deadline_at > wall, Job.generation_deadline_at))),
        func.min(case((and_(Job.generation_deadline_at.is_(None), Job.created_at > wall - span), Job.created_at))),
    ).filter(Job.status.in_(("queued", "running"))).one()
    candidates = ([utc(explicit)] if explicit is not None else [])
    if legacy is not None:
        candidates.append(utc(legacy) + span)
    _NEXT_EXPIRY_POLL = (
        monotonic + (min(candidates) - wall).total_seconds() if candidates else None
    )


class QueuedJob(tuple):
    """One polled row: (job_id, clinic_id), and whether it can only be a draft.

    A job past its last useful resume (ai_service_wait.last_useful_resume) has
    no time left to fund any stage: claimed, it is delivered as the JOB_LIMIT
    doctor draft without a paid call. Such a claim is admitted past the process
    ceiling and the clinic share, because waiting for a slot can only end in
    expiry, and a draft costs a few database reads.
    """

    draft_only: bool

    def __new__(cls, job_id: str, clinic_id: int, draft_only: bool = False):
        row = super().__new__(cls, (job_id, clinic_id))
        row.draft_only = draft_only
        return row


def _draft_due_cutoff() -> datetime:
    """Queued jobs whose deadline is at or before this can only be a draft."""
    from app.features.plan_generation.jobs.ai_service_wait import last_useful_resume

    now = datetime.now(timezone.utc)
    return now + (now - last_useful_resume(now))


def _queued_jobs() -> list[tuple[str, int]]:
    global _NEXT_EXPIRY_POLL
    _NEXT_EXPIRY_POLL = None
    from sqlalchemy import func as sa_func

    from app.models.plan_generation_job import PlanGenerationJob

    db = SessionLocal()
    try:
        from app.features.plan_generation.infrastructure.job_deadline import expire_due_jobs
        expire_due_jobs(db)
        db.commit()
        # ROUND-ROBIN ACROSS CLINICS, NOT GLOBAL FIFO.
        #
        # `ORDER BY created_at, id LIMIT 20` is a single-tenant order. A clinic
        # that enqueues twenty cases owns the entire dispatch window and every
        # other clinic waits behind it -- attack 13 of the 2026-09-03
        # adversarial audit, which found all six head-of-queue rows belonging to
        # one clinic. The per-clinic admission quota in the dispatcher cannot fix
        # that alone: it defers the greedy rows, but the victim clinic's row is
        # still outside the window, so the process idles instead of serving it.
        #
        # Ranking each clinic's own queue and ordering by that rank takes every
        # clinic's oldest job first, then every clinic's second, and so on.
        # Arrival order still decides WITHIN a clinic, and between two clinics
        # whose jobs hold the same rank.
        #
        # ... AND THE RANK STARTS AT WHAT THE CLINIC ALREADY RUNS, fleet-wide.
        # A queue-only rank gave a backlogged clinic's next job rank 1, older
        # than a newcomer's rank 1, so it won every freed slot on every process;
        # the process ceiling is derived from the pool (`_max_inflight`, 1 at
        # the P0 shape), and wherever it is 3 or less the per-clinic cap
        # (min(3, ceiling)) never binds, so nothing else stopped it (P2-T3
        # review). Counting `running` jobs into the rank yields the next slot
        # to a clinic with none, and skips nobody: a clinic alone still fills
        # every free slot.
        running = (
            db.query(
                PlanGenerationJob.clinic_id.label("clinic_id"),
                sa_func.count().label("running_jobs"),
            )
            .filter(PlanGenerationJob.status == "running")
            .group_by(PlanGenerationJob.clinic_id)
            .subquery()
        )
        clinic_rank = sa_func.coalesce(running.c.running_jobs, 0) + sa_func.row_number().over(
            partition_by=PlanGenerationJob.clinic_id,
            order_by=(PlanGenerationJob.created_at, PlanGenerationJob.id),
        )
        # ... BUT A JOB THAT ALREADY STARTED RESUMES BEFORE ANY FRESH ADMISSION
        # (directive Q2: keep capacity for jobs approaching verification and
        # completion). `attempt_count > 0` means it was claimed: its completed
        # stages are paid checkpoints and its immutable deadline (v1188) has been
        # running since admission; only an interruption (AI-service wait, lost
        # lease, restart) put it back here. Ranked by clinic alone, a fresh
        # request from an idle clinic took the next free slot ahead of it, and
        # the resumed job reached its last useful resume as an unverified draft.
        # Started jobs go earliest deadline first; fresh work keeps the
        # running-aware round robin above, and the dispatcher's per-clinic share
        # still applies to both. Compared, never computed: a legacy row without
        # a deadline stamp is ordered by its creation instant.
        from sqlalchemy import case

        started = PlanGenerationJob.attempt_count > 0
        rows = (
            db.query(PlanGenerationJob.id, PlanGenerationJob.clinic_id)
            .outerjoin(running, running.c.clinic_id == PlanGenerationJob.clinic_id)
            .filter(PlanGenerationJob.status == "queued", PlanGenerationJob.worker_id.is_(None))
            .order_by(
                case((started, 0), else_=1),
                case((started, sa_func.coalesce(PlanGenerationJob.generation_deadline_at,
                                                 PlanGenerationJob.created_at)), else_=None),
                clinic_rank,
                PlanGenerationJob.created_at,
                PlanGenerationJob.id,
            )
            .limit(_QUEUE_POLL_WINDOW)
            .all()
        )
        # A JOB WAITING FOR THE AI SERVICE IS CLAIMED AFTER ITS BACKOFF, by any
        # process: the moment is on its durable wait event
        # (ai_service_wait.not_yet_due). The window is wider than the batch so
        # waiting rows at the head of the queue do not starve the rows behind.
        from app.features.plan_generation.jobs.ai_service_wait import not_yet_due

        _remember_next_expiry_poll(db)
        waiting = not_yet_due(db, [job_id for job_id, _ in rows])
        rows = [row for row in rows if str(row[0]) not in waiting][:20]
        # JOBS THAT CAN ONLY BE A DRAFT NOW go first, wherever their rank and
        # whatever wait they are on: a slot or a backoff can only end in
        # expiry for them (preview 2026-10-07: job 4afc5a81 expired queued).
        from app.features.plan_generation.application.dispatch_budget import generation_deadline_seconds

        from sqlalchemy import and_, or_

        cutoff = _draft_due_cutoff()
        # Compared, never computed, in SQL (as job_deadline.expired_predicate):
        # a legacy row without a stamp is due by its creation instant.
        due = [
            str(job_id)
            for (job_id,) in db.query(PlanGenerationJob.id)
            .filter(PlanGenerationJob.status == "queued", PlanGenerationJob.worker_id.is_(None),
                    or_(PlanGenerationJob.generation_deadline_at <= cutoff,
                        and_(PlanGenerationJob.generation_deadline_at.is_(None),
                             PlanGenerationJob.created_at
                             <= cutoff - timedelta(seconds=generation_deadline_seconds()))))
            .order_by(PlanGenerationJob.created_at, PlanGenerationJob.id)
            .limit(_QUEUE_POLL_WINDOW)
            .all()
        ]
        clinics = dict(
            db.query(PlanGenerationJob.id, PlanGenerationJob.clinic_id)
            .filter(PlanGenerationJob.id.in_(due)).all()
        ) if due else {}
        # Ids and tenants only. Whole rows decrypted every request payload,
        # result and checkpoint of every queued job on every tick (A-DB-3);
        # _run_job reads the payload of the one job it actually starts.
        # `clinic_id` is the durable row's, never a request body's.
        return [QueuedJob(job_id, int(clinics[job_id]), True) for job_id in due] + [
            QueuedJob(str(job_id), int(clinic_id)) for job_id, clinic_id in rows if str(job_id) not in due
        ]
    finally:
        db.close()


def _max_inflight() -> int:
    """Generations this process runs at once: at most one per pooled connection,
    keeping one connection for requests, and lower only when
    PLAN_GENERATION_MAX_INFLIGHT says so.

    The configured default of 6 ran against a three-connection pool in
    production (review F3), so the ceiling is derived from the pool budget and
    the setting can only narrow it. Read per call, so either can change without
    a redeploy.
    """
    from app.core.config import get_settings
    from app.db.database import compute_pool_budget

    # Not guarded: compute_pool_budget parses env vars through helpers that
    # catch bad values and divides by a process count of at least 1, so it does
    # not raise. If it ever did, plan_job_dispatch_failed would say so loudly
    # instead of a silent fallback sizing the process wrong.
    ceiling = max(1, int(compute_pool_budget()["per_process_total"]) - 1)
    try:
        configured = int(get_settings().PLAN_GENERATION_MAX_INFLIGHT)
    except Exception:  # never let a config read stop the dispatcher
        configured = ceiling
    # ponytail: one generation per connection assumes each holds at most one at
    # a time (P2-T2); the evidence fan-out can briefly take three. Lower the
    # setting if the concurrency gate shows pool waits.
    return max(1, min(configured, ceiling))


# A hard safety cap on one tenant's share of this process, NOT the fairness
# mechanism. Fairness is the poll's running-aware rank (`_queued_jobs`), which
# yields the next slot to a clinic with nothing running. This cap was chosen as
# half of the old default ceiling of 6; the ceiling is now derived from the pool
# (`_max_inflight`, 1 at the P0 shape), so it clamps to the ceiling and
# binds only where the ceiling is wider than 3. It stays configuration, not a
# constant, because the right share depends on tenant count and arrival rate,
# and neither is measured yet.
_DEFAULT_MAX_INFLIGHT_PER_CLINIC = 3
_MAX_INFLIGHT_PER_CLINIC_ENV = "PLAN_GENERATION_MAX_INFLIGHT_PER_CLINIC"


def _max_inflight_per_clinic() -> int:
    """One tenant's share of this process's generation slots.

    Read per call from the environment, like `_max_inflight()` beside it, so the
    share can be widened during an incident without a redeploy. Clamped to the
    process ceiling, because a per-tenant bound above the process bound is not a
    bound.
    """
    raw = os.environ.get(_MAX_INFLIGHT_PER_CLINIC_ENV)
    limit = _DEFAULT_MAX_INFLIGHT_PER_CLINIC
    if raw not in (None, ""):
        try:
            limit = int(raw)
        except ValueError:
            logger.warning(
                "plan_job_clinic_quota_unparsable %s=%r - using %d",
                _MAX_INFLIGHT_PER_CLINIC_ENV,
                raw,
                _DEFAULT_MAX_INFLIGHT_PER_CLINIC,
            )
    return max(1, min(limit, _max_inflight()))


def _sweep_stuck_jobs() -> dict[str, Any]:
    """Run the EXISTING recovery sweeps once, synchronously.

    `recover_orphaned_jobs` is the one orphan recovery there is (the host's
    startup sweep is gone; this clock is its only caller), with ownership and
    heartbeat evidence and the MAX_ATTEMPTS budget, and `recover_stuck_approvals` is the approving-claim repair beside
    it. This only gives them a clock.

    `schedule` records ids instead of calling `schedule_job`: this runs in an
    executor thread, and `schedule_job` sets an `asyncio.Event`, which is not
    thread-safe. Nothing is lost by recording — `schedule_job` discards both of
    its arguments and only wakes the dispatcher, which `_sweep_loop` does from
    the event loop whenever this re-queued anything.

    `running` only: `queued` + unowned is exactly what
    `_queued_jobs` polls for, so such a row is either about to be
    claimed or is deliberately waiting behind `_max_inflight()` backpressure.
    Re-queueing it would tell the doctor their waiting job was "resuming after
    restart", which is not true.
    """
    from app.features.plan_generation.jobs.recovery import (
        recover_orphaned_jobs,
        recover_stuck_approvals,
    )

    resumed: list[str] = []
    db = SessionLocal()
    try:
        failed: list[str] = []
        if _db_quiet_for_staleness_window():
            orphans = recover_orphaned_jobs(
                db,
                schedule=lambda job_id, _payload: resumed.append(job_id),
                statuses=("running",),
            )
            failed = list(orphans.failed)
        else:
            logger.warning(
                "plan_job_orphan_sweep_deferred reason=database_not_seen_reachable_for_staleness_window"
            )
        # EACH REPAIR ON ITS OWN. One approving row this slot could not read
        # raised out of the approval repair on every sweep, and the
        # completion-notice reconcile after it never ran (ledger OM-11). The
        # approval repair now skips such a row itself; this keeps any other
        # failure in one repair from silencing the next.
        approvals_completed: list[str] = []
        approvals_released: list[str] = []
        try:
            approvals = recover_stuck_approvals(db)
            approvals_completed = list(approvals.completed)
            approvals_released = list(approvals.released)
        except Exception as exc:
            _note_db_failure(exc)
            db.rollback()
            logger.exception("plan_job_approval_sweep_failed")
        from app.services.generation_notifications import reconcile_completion_notices

        notices = reconcile_completion_notices(db.get_bind())
        # Usage rows a finished job lost to an outage longer than its own
        # terminal retry window are rebuilt from the call ledger (OM-14).
        usage_replayed: list[str] = []
        try:
            from app.features.plan_generation.infrastructure.usage_reconciliation import (
                replay_unlogged_terminal_usage,
            )

            usage_replayed = replay_unlogged_terminal_usage(db)
        except Exception as exc:
            _note_db_failure(exc)
            db.rollback()
            logger.exception("plan_usage_replay_sweep_failed")
        # A terminal job whose worker died between its write and its watchdog
        # audit is audited here, bounded (directive 2026-10-16 §5: reconciliation,
        # not polling). The sweep already runs; this adds one indexed SELECT. In
        # its OWN session: an audit commits, and this session holds work the
        # steps above staged without committing (A-DUR-10, full gate 2026-10-16).
        watchdog_audited: list[str] = []
        try:
            from app.features.plan_generation.infrastructure.watchdog_audit import reconcile as reconcile_watchdog

            watchdog_audited = reconcile_watchdog(limit=10)
        except Exception as exc:
            _note_db_failure(exc)
            db.rollback()
            logger.exception("plan_watchdog_reconcile_sweep_failed")
        return {
            "usage_replayed": usage_replayed,
            "watchdog_audited": watchdog_audited,
            "resumed": resumed,
            "failed": failed,
            "approvals_completed": approvals_completed,
            "approvals_released": approvals_released,
            # Counts, not the dict: a non-empty dict is truthy, so every idle
            # sweep logged a warning (8,519 in 14 days, review §2).
            "notices_recovered": notices["recovered"],
            "notices_deferred": notices["deferred"],
        }
    except Exception as exc:
        # NOTED HERE, WHERE IT HAPPENED. This runs in an executor thread that
        # outlives `_sweep_loop`'s wait_for: a sweep that timed out and THEN
        # met an unreachable database raised into a future nobody awaited, the
        # outage was never noted, and the next sweep adopted orphans as if the
        # database were healthy (orphans recovered twice under a loaded host,
        # 2026-09-26). `_note_db_failure` keeps only reachability evidence and
        # is one float assignment, so a thread may call it.
        _note_db_failure(exc)
        raise
    finally:
        db.close()


def _consume_abandoned_poll(done: asyncio.Future) -> None:
    """Read an abandoned poll's outcome so its error is noted, never orphaned."""
    if done.cancelled():
        return
    exc = done.exception()
    if exc is not None:
        _note_db_failure(exc)


async def _dispatcher_loop() -> None:
    global _LAST_DISPATCH_REPORT, _DB_ERROR_CRASHES
    poll: asyncio.Future | None = None  # the queue poll in flight, if any
    failures = 0  # consecutive failed passes: the backoff step
    traced_at: float | None = None  # this loop's last outage traceback
    untraced = 0
    while True:
        try:
            # Cleared BEFORE the poll: a wake that lands while the poll is in
            # flight (an enqueue, a finished job) triggers the next poll instead
            # of being cleared unseen and waiting out the idle interval.
            _DISPATCH_WAKE.clear()
            # DISPATCH ONLY. The queue poll is this loop's reason to exist; the
            # recovery sweep is a background repair. Run in this loop, a sweep
            # that blocked took the whole pipeline down with it -- and it ran on
            # the FIRST iteration, so no job was ever claimed by that process.
            # Observed live 2026-09-02: three jobs, including a trivial control
            # case with attempt_count 0, sat queued+unowned with liveness
            # "stuck" while "[OK] Plan job dispatcher started" appeared in the
            # logs and no sweep ever completed. The sweep now has its own task,
            # `_sweep_loop`, which wakes this loop when it re-queues a job.
            #
            # BOUNDED. `db_in_thread` hands the work to the default executor,
            # whose thread pool is shared with every other database call in the
            # process; if that pool is saturated the await never returns and
            # this loop stops serving the queue with no error and no log line.
            # A poll that cannot complete in fifteen seconds is abandoned and
            # retried on the next tick.
            #
            # SINGLE-FLIGHT (UA-2). An abandoned poll is not stopped: its
            # executor thread still holds a pooled connection until the
            # database answers. Starting a fresh poll every tick under a hung
            # database stacked one held connection per tick until the pool
            # was gone. While the last poll is still running, no new one starts.
            if poll is not None and not poll.done():
                queued = []
            else:
                poll = asyncio.ensure_future(db_in_thread(_queued_jobs))
                poll.add_done_callback(_consume_abandoned_poll)
                try:
                    queued = await asyncio.wait_for(
                        asyncio.shield(poll), timeout=_QUEUE_POLL_TIMEOUT_SECONDS
                    )
                except TimeoutError:
                    _note_db_failure()
                    logger.error(
                        "plan_job_queue_poll_timed_out after %ss - retrying once it returns",
                        _QUEUE_POLL_TIMEOUT_SECONDS,
                    )
                    queued = []

            # THE LOOP STATES ITS OWN CONDITION.
            #
            # Production 2026-09-02: jobs sat queued+unowned with attempt_count 0
            # while "[OK] Plan job dispatcher started" appeared repeatedly in the
            # logs. Nothing distinguished "the poll ran and found nothing", "the
            # poll never ran", and "the poll found work and refused to dispatch
            # it" -- so three separate hypotheses were argued from the same
            # silence. Every one of them was wrong, and each cost a deploy.
            #
            # One line, once a minute, and only while there is queued work or
            # something in flight: what the poll SAW, what this process is
            # already running, and what its ceiling is. Silence now means an
            # empty queue and nothing else.
            # ... and it states it UNCONDITIONALLY.
            #
            # The condition below used to require `queued or _INFLIGHT_TASKS`,
            # which reintroduced the very ambiguity this line was written to
            # remove: silence meant "the queue is empty" AND "the loop is dead",
            # and nothing told them apart. Staging, 2026-09-03: one job sat
            # queued and unowned for ten minutes; `/health` said "no live
            # worker", the startup line "[OK] Plan job dispatcher started"
            # was in the log, the recovery sweep had run inside this very loop
            # two minutes after the job arrived — and there was no poll line to
            # say whether the loop had seen the queue since. Diagnosing it took
            # a slot restart that destroyed the evidence.
            #
            # One line a minute, always. An idle system prints `queued=0
            # inflight=0`; a dead loop prints nothing, and the difference is now
            # visible without a restart.
            _now = time.monotonic()
            if _now - _LAST_DISPATCH_REPORT >= 60.0:
                _LAST_DISPATCH_REPORT = _now
                from app.features.plan_generation.jobs import queue_wake

                _wake = queue_wake.status()
                logger.info(
                    "plan_job_dispatch_poll queued=%d inflight=%d max_inflight=%d "
                    "dispatched_ids=%d wake_listener=%s wakes=%d db_error_crashes=%d",
                    len(queued),
                    len(_INFLIGHT_TASKS),
                    _max_inflight(),
                    len(_DISPATCHED_IDS),
                    "up" if _wake["listening"] else "down",
                    _wake["wakes"],
                    _DB_ERROR_CRASHES,
                )
                _DB_ERROR_CRASHES = 0
            for crashed_id in [key for key, until in _CRASHED_UNTIL.items() if until <= _now]:
                del _CRASHED_UNTIL[crashed_id]

            pass_policy = _claim_policy() if queued else None
            if pass_policy is None:
                queued = []
            elif not _real_api_gate_allows_claims():
                # NEVER-FAIL e8 holds the queue while no paid request may go
                # out. A job past its last useful resume can only be the
                # JOB_LIMIT draft, which makes no paid call (the provider still
                # checks the gate before any request): held, the immutable
                # deadline expired it as `failed` instead (preview 2026-10-07,
                # three jobs enqueued, never claimed, expired at 240 s).
                queued = [row for row in queued if getattr(row, "draft_only", False)]
            # How many jobs each clinic still has waiting in this pass: the
            # per-clinic share is only contended while another clinic waits.
            waiting_clinics: dict[int, int] = {}
            for job_id, clinic_id in queued:
                if job_id not in _DISPATCHED_IDS and job_id not in _CRASHED_UNTIL:
                    waiting_clinics[clinic_id] = waiting_clinics.get(clinic_id, 0) + 1
            deferred_for_share = False
            for queued_job in queued:
                job_id, clinic_id = queued_job
                if job_id in _DISPATCHED_IDS or job_id in _CRASHED_UNTIL:
                    continue
                # A job that can only be a draft is never held for a slot or a
                # share: holding it can only end in expiry (QueuedJob).
                draft_only = getattr(queued_job, "draft_only", False)
                # BACKPRESSURE, not fan-out.
                #
                # Every queued row used to become a task immediately, up to 20
                # per ~1s poll, with no ceiling. Downstream is finite -- DB pool,
                # provider rate limits, CPU -- so a burst did not degrade
                # gracefully; it failed every in-flight generation together,
                # including ones nearly complete. Stopping here leaves the rest
                # `queued` in Postgres, the ledger, to be claimed as capacity
                # frees. A doctor waits a little longer instead of everyone's
                # generation dying at once.
                if len(_INFLIGHT_TASKS) - len(_DRAFT_ONLY_IDS) >= _max_inflight() and not draft_only:
                    logger.info(
                        "plan_job_dispatch_at_capacity inflight=%d limit=%d deferred=%s",
                        len(_INFLIGHT_TASKS),
                        _max_inflight(),
                        job_id,
                    )
                    break
                # PER-TENANT SHARE OF THE PROCESS.
                #
                # `continue`, not `break`: deferring the greedy clinic only
                # helps if the clinic behind it is still dispatched in the same
                # pass. Breaking here would convert starvation into an idle
                # process, which is worse for everyone.
                if not draft_only and _clinic_share_defers(clinic_id, waiting_clinics):
                    _note_clinic_throttled(clinic_id)
                    deferred_for_share = True
                    continue
                waiting_clinics[clinic_id] -= 1
                _clear_clinic_throttle(clinic_id)
                if _WOKEN_BY_POLL:
                    # The fallback, made visible: no wake reached this process
                    # for this job, so it waited up to the idle interval.
                    from app.features.plan_generation.jobs import queue_wake

                    logger.warning(
                        "plan_job_claimed_by_idle_poll job_id=%s wake_listener=%s",
                        job_id,
                        "up" if queue_wake.status()["listening"] else "down",
                    )
                _DISPATCHED_IDS.add(job_id)
                if draft_only:
                    _DRAFT_ONLY_IDS.add(job_id)
                else:
                    _INFLIGHT_BY_CLINIC[clinic_id] = _INFLIGHT_BY_CLINIC.get(clinic_id, 0) + 1
                _POLICY_BY_JOB[job_id] = pass_policy
                task = asyncio.create_task(_run_job(job_id=job_id))
                _INFLIGHT_TASKS.add(task)
                # Keyed as well as pooled, so a cancel can reach THIS job rather
                # than waiting for its next stage boundary.
                _TASK_BY_JOB[job_id] = task

                def _done(
                    completed: asyncio.Task,
                    *,
                    dispatched_id: str = job_id,
                    dispatched_clinic: int = clinic_id,
                    dispatched_draft_only: bool = draft_only,
                ) -> None:
                    _INFLIGHT_TASKS.discard(completed)
                    _DRAFT_ONLY_IDS.discard(dispatched_id)
                    _TASK_BY_JOB.pop(dispatched_id, None)
                    _POLICY_BY_JOB.pop(dispatched_id, None)
                    _DISPATCHED_IDS.discard(dispatched_id)
                    remaining = _INFLIGHT_BY_CLINIC.get(dispatched_clinic, 0) - (0 if dispatched_draft_only else 1)
                    if remaining > 0:
                        _INFLIGHT_BY_CLINIC[dispatched_clinic] = remaining
                    else:
                        # Popped rather than left at 0, so the map holds only
                        # clinics that are actually generating.
                        _INFLIGHT_BY_CLINIC.pop(dispatched_clinic, None)
                    crashed = None if completed.cancelled() else completed.exception()
                    if crashed is not None:
                        # A job that crashes before its claim is still queued.
                        # It sits out one idle interval, so the wake below
                        # refills its slot with the next row, not with it.
                        _CRASHED_UNTIL[dispatched_id] = time.monotonic() + _IDLE_POLL_SECONDS
                        _log_task_crash(dispatched_id, crashed)
                    # A freed slot is refilled now, not at the next idle poll.
                    _DISPATCH_WAKE.set()

                task.add_done_callback(_done)
            if deferred_for_share and len(_INFLIGHT_TASKS) - len(_DRAFT_ONLY_IDS) < _max_inflight():
                # A job was deferred for a clinic this pass then served, and a
                # slot is still free: poll again now rather than idle beside it.
                _DISPATCH_WAKE.set()
            failures = 0
            await _idle_wait()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            _note_db_failure(exc)
            now = _clock()
            if not _db_unreachable(exc):
                logger.exception("plan_job_dispatch_failed")
            # Keyed on the last trace, not on a good pass in between: under
            # 53300 pooled connections keep working and only new connects are
            # refused, so failed polls alternate with good ones.
            elif traced_at is None or now - traced_at >= _DISPATCH_FAILURE_LOG_INTERVAL_S:
                logger.exception(
                    "plan_job_dispatch_failed cause=database_unreachable untraced_since_last=%d",
                    untraced,
                )
                traced_at, untraced = now, 0
            else:
                untraced += 1
            await _pause(_DISPATCH_BACKOFF_S[min(failures, len(_DISPATCH_BACKOFF_S) - 1)])
            failures += 1


async def _sweep_loop() -> None:
    """The recovery sweep on its own clock, so a slow sweep never delays a claim.

    It ran inside the dispatch loop, awaited, for up to 30 s at a time: 14
    production timeouts, each a dispatcher that claimed nothing (review §2).
    """
    while True:
        await asyncio.sleep(_STUCK_SWEEP_INTERVAL_SECONDS)
        try:
            swept = await asyncio.wait_for(
                db_in_thread(_sweep_stuck_jobs), timeout=_STUCK_SWEEP_TIMEOUT_SECONDS
            )
            if any(swept.values()):
                logger.warning(
                    "plan_job_stuck_sweep resumed=%s failed=%s approvals_completed=%s "
                    "approvals_released=%s notices_recovered=%s notices_deferred=%s "
                    "usage_replayed=%s watchdog_audited=%s",
                    len(swept["resumed"]),
                    len(swept["failed"]),
                    len(swept["approvals_completed"]),
                    len(swept["approvals_released"]),
                    swept["notices_recovered"],
                    swept["notices_deferred"],
                    len(swept.get("usage_replayed") or ()),
                    len(swept.get("watchdog_audited") or ()),
                )
            if swept["resumed"]:
                _DISPATCH_WAKE.set()
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            # Not an outage: a sweep also times out on a saturated executor or
            # a slow query while the database answers, and noting it deferred
            # orphan recovery for as long as that lasted. The queue poll's own
            # timeout notes a hung database on every pass.
            logger.error(
                "plan_job_stuck_sweep_timed_out after %ss - dispatch continues",
                _STUCK_SWEEP_TIMEOUT_SECONDS,
            )
        except Exception as exc:
            _note_db_failure(exc)
            # A failed sweep never stops the loop; the next interval tries again.
            logger.exception("plan_job_stuck_sweep_failed")


# First pass after start: lets the process finish booting before it reads the
# registry. An operations delay, not a clinical value.
_EMBEDDING_FIRST_PASS_DELAY_SECONDS = 30.0
# A pass that hangs is abandoned; the next interval tries again.
_EMBEDDING_PASS_TIMEOUT_SECONDS = 600.0


async def _registry_embedding_loop() -> None:
    """Keep stored registry vectors current on a fixed interval (SILENT-1).

    Each pass is incremental, ledgered, bounded and single-flight
    (registry_embedding_maintenance); its condition is on /health and a
    degraded condition in a deployed environment is an operator alert.
    """
    from app.features.plan_generation.infrastructure.registry_embedding_maintenance import (
        note_maintenance_failure,
        run_registry_embedding_maintenance,
    )
    from app.features.plan_generation.settings import get_plan_v2_settings

    await asyncio.sleep(_EMBEDDING_FIRST_PASS_DELAY_SECONDS)
    while True:
        try:
            await asyncio.wait_for(
                run_registry_embedding_maintenance(), timeout=_EMBEDDING_PASS_TIMEOUT_SECONDS
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - recorded and alerted; never stop the loop
            logger.exception("registry_embedding_maintenance_pass_failed")
            note_maintenance_failure(f"pass_failed:{type(exc).__name__}")
        try:
            interval = float(get_plan_v2_settings().PLAN_GENERATION_EMBEDDING_REFRESH_INTERVAL_SECONDS)
        except Exception:  # noqa: BLE001
            interval = 900.0
        await asyncio.sleep(interval)


def _clinic_share_defers(clinic_id: int, waiting_clinics: dict[int, int]) -> bool:
    """Whether this clinic's next job waits for its share of the process.

    THE SHARE IS WORK-CONSERVING, WITH ONE SLOT HELD OPEN. It exists so one
    clinic cannot hold every slot while ANOTHER clinic's job waits or arrives;
    past its share a clinic uses free slots, all but the last. Preview, 2026-10-07: four
    doctors of one clinic submitted together, one process took three, and the
    fourth (job 4afc5a81) sat queued 153.4 s with three slots free until its
    immutable 240 s deadline could no longer fund its first stage - the very
    failure `_note_clinic_throttled` was written to make visible.
    """
    share = _max_inflight_per_clinic()
    if _INFLIGHT_BY_CLINIC.get(clinic_id, 0) < share:
        return False
    # Deferred for a clinic that still waits and can use the slot (under its
    # own share); two clinics both over their share would otherwise each defer
    # to the other and leave the slot idle.
    if any(count > 0 and _INFLIGHT_BY_CLINIC.get(other, 0) < share
           for other, count in waiting_clinics.items() if other != clinic_id):
        return True
    # ONE SLOT STAYS FREE FOR THE NEXT CLINIC. Past its share a clinic takes a
    # free slot only while another stays free: taking the last one made a
    # clinic arriving a moment later wait a whole generation (concurrency gate,
    # 2026-10-07: clinic A held all four slots while clinic B's job waited).
    free = _max_inflight() - (len(_INFLIGHT_TASKS) - len(_DRAFT_ONLY_IDS))
    return free <= 1


def _note_clinic_throttled(clinic_id: int) -> None:
    """Record and announce that this tenant's quota is binding.

    Names the tenant and how long it has been waiting, because the failure this
    quota introduces -- a clinic whose jobs sit queued while the process has
    free slots -- is otherwise indistinguishable from a slow provider. Rate
    limited per clinic so a clinic parked behind its quota for an hour costs two
    log lines a minute, not two thousand.
    """
    now = time.monotonic()
    since = _CLINIC_THROTTLED_SINCE.setdefault(clinic_id, now)
    last_logged = _CLINIC_THROTTLE_LOGGED_AT.get(clinic_id)
    if last_logged is not None and now - last_logged < _CLINIC_THROTTLE_LOG_INTERVAL_S:
        return
    _CLINIC_THROTTLE_LOGGED_AT[clinic_id] = now
    logger.warning(
        "plan_job_clinic_quota_deferred clinic_id=%s inflight=%d limit=%d waiting_s=%.1f",
        clinic_id,
        _INFLIGHT_BY_CLINIC.get(clinic_id, 0),
        _max_inflight_per_clinic(),
        now - since,
    )


def _clear_clinic_throttle(clinic_id: int) -> None:
    """Close a throttle episode, stating what it cost this tenant."""
    started = _CLINIC_THROTTLED_SINCE.pop(clinic_id, None)
    _CLINIC_THROTTLE_LOGGED_AT.pop(clinic_id, None)
    if started is not None:
        logger.info(
            "plan_job_clinic_quota_released clinic_id=%s waited_s=%.1f",
            clinic_id,
            time.monotonic() - started,
        )


def inflight_job_count() -> int:
    """How many generations this process is currently running."""
    return len(_INFLIGHT_TASKS)


# The drain gives every run its generation deadline plus the one finalization
# tail the job watchdog also allows (dispatch_budget), never more.
from app.features.plan_generation.application.dispatch_budget import (  # noqa: E402
    GENERATION_FINALIZATION_TAIL_SECONDS as DRAIN_FINALIZATION_SECONDS,
)


def shutdown_drain_ceiling_seconds() -> float:
    """The longest a graceful shutdown waits for in-flight generations.

    Every provider call is cut to what remains of the one generation deadline
    (dispatch_budget.bind_to_generation_deadline), so no run can still be paying
    for work past the attempt deadline after its first dispatch. The
    server's own stop budgets (start.sh --graceful-timeout, the compose
    stop_grace_period) are sized from this number.
    """
    from app.features.plan_generation.application.dispatch_budget import (
        generation_deadline_seconds,
    )

    return float(generation_deadline_seconds()) + DRAIN_FINALIZATION_SECONDS


async def drain_inflight_jobs(*, ceiling_s: float | None = None) -> dict[str, int]:
    """Let this process's running generations FINISH, then cancel what is left.

    A deploy used to cancel every running generation at once (register RC-1):
    a provider request in flight lost its answer (store=False, so it can never
    be fetched later), the next process found the dispatch unresolved, the job
    failed CANDIDATE_DISPATCH_UNRESOLVED, Retry was refused, and the doctor's
    next Generate bought every completed call again. Stopping new claims first
    (stop_job_dispatcher) and then waiting for each run up to its own
    generation deadline plus the finalization tail means a deploy completes the
    generation it interrupts instead of destroying it. Only a run still going
    past that bound - which the deadline arithmetic forbids - is cancelled, and
    its row is released by the caller exactly as before.
    """
    tasks = [task for task in list(_INFLIGHT_TASKS) if not task.done()]
    if not tasks:
        return {"drained": 0, "cancelled": 0}
    from app.features.plan_generation.application.dispatch_budget import (
        generation_deadline_seconds,
    )

    now = time.monotonic()
    ceiling = shutdown_drain_ceiling_seconds() if ceiling_s is None else float(ceiling_s)
    job_of = {task: job for job, task in _TASK_BY_JOB.items()}
    # A run that has not read its deadline yet (just claimed) has all of it.
    run_deadlines = [
        _GENERATION_DEADLINE_BY_JOB.get(job_of.get(task, ""), now + generation_deadline_seconds())
        for task in tasks
    ]
    wait_until = min(now + ceiling, max(run_deadlines) + DRAIN_FINALIZATION_SECONDS)
    logger.info(
        "plan_job_shutdown_drain_started inflight=%d wait_s=%.1f", len(tasks), wait_until - now
    )
    done, pending = await asyncio.wait(tasks, timeout=max(0.0, wait_until - now))
    for task in pending:
        _CANCEL_REASON[job_of.get(task, "")] = "shutdown_drain"
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)
    logger.info(
        "plan_job_shutdown_drain_finished drained=%d cancelled=%d", len(done), len(pending)
    )
    return {"drained": len(done), "cancelled": len(pending)}


def inflight_job_count_for_clinic(clinic_id: int) -> int:
    """How many of them belong to one tenant — the quantity the quota bounds."""
    return _INFLIGHT_BY_CLINIC.get(clinic_id, 0)


def cancel_inflight_job(job_id: str) -> bool:
    """Stop a running generation in THIS process. True if a task was cancelled.

    Best-effort by design, and deliberately not the only mechanism: with
    WEB_CONCURRENCY workers the DELETE may land in a different process from the
    one generating. False here means "not mine", not "cannot be stopped" -- the
    owning process still halts at its next stage boundary, because `report()`
    refuses to advance a row that is no longer `running`.
    """
    task = _TASK_BY_JOB.get(job_id)
    if task is None or task.done():
        return False
    _CANCEL_REASON[job_id] = "cancelled_by_request"
    task.cancel()
    logger.info("generation_cancelled_in_process job_id=%s", job_id)
    return True


async def _heartbeat_loop(
    job_id: str, owner: asyncio.Task | None = None, *, abandon_on_loss: bool = True
) -> None:
    """Publish liveness for `job_id` until cancelled, and ABANDON the run if it
    is no longer ours.

    This is what turns "is the job alive?" from an assumption into a fact. Without
    it, recovery can only guess from startup timing — and guesses wrong under
    App Service's overlapped container recycle.

    The heartbeat owns a fresh, short-lived Session on every beat.  It must not
    share the generation state-machine Session: both operations run through the
    default executor, and a sync SQLAlchemy Session cannot be used concurrently
    from those two threads.  Sharing it allowed a terminal state write to block
    before PostgreSQL ever saw the UPDATE.

    ``owner`` is the task actually running the generation. It exists because
    LEARNING that the job was lost and merely stopping the beat is not enough:
    every terminal write is fenced on ``worker_id``, so a displaced worker
    cannot corrupt state -- but its asyncio task went on making frontier-tier
    calls for a job another worker had already re-adopted, and the organisation
    paid twice for one clinical request. This beat is the only thing that
    notices ownership loss mid-call, so it is the thing that must act on it. The
    mechanism is the one the shutdown drain already uses (``task.cancel()``,
    app/main.py:520, and ``cancel_inflight_job`` beside it); ``_TASK_BY_JOB`` is
    the fallback when no owner was passed.

    This is safe to do UNCONDITIONALLY because ``_run_job_inner`` cancels this
    loop the instant the generation phase ends, before any terminal write. So a
    beat that finds the row is not ours can only mean the run was displaced --
    re-queued, re-claimed, reaped or cancelled -- and in every one of those the
    remaining work is already fenced out and purely wasted money.

    ``abandon_on_loss=False`` is the BOOKKEEPING beat (ledger OM-9, C6-9). The
    paid work is over, but the ledger write, the result serialisation and the
    fenced terminal write still need the claim: with no beat, bookkeeping that
    outlasted the staleness window (a slow database waited out for a minute,
    a large result) let the sweep re-queue a finished job and run it again.
    This beat keeps the lease and never cancels anything; our own terminal
    write ends it.
    """
    while True:
        await asyncio.sleep(HEARTBEAT_INTERVAL_SECONDS)
        heartbeat_db = SessionLocal()
        try:
            still_ours = await SqlJobRepo(heartbeat_db).heartbeat(job_id=job_id)
        except Exception as exc:
            _note_db_failure(exc)
            # A transient DB blip must not kill a running generation; the next
            # beat re-establishes liveness well inside HEARTBEAT_STALE_SECONDS.
            logger.warning("plan_job_heartbeat_failed job_id=%s", job_id, exc_info=True)
            continue
        finally:
            await _close_off_loop(heartbeat_db)
        if not still_ours:
            if not abandon_on_loss:
                # Our own terminal write, or a displacement the fenced
                # terminal write will also see. Nothing to cancel either way.
                return
            # We no longer own this row (reclaimed, cancelled, or requeued).
            logger.warning("plan_job_heartbeat_lost_ownership job_id=%s", job_id)
            from app.features.plan_generation.infrastructure.call_recorder import (
                calls_in_flight,
            )

            if calls_in_flight(job_id):
                # A PAID REQUEST IS ON THE WIRE (forensic R6-02). Cancelling it
                # aborts an answer that is already billed and that the job's
                # next owner could replay: the exact reservation holder may
                # still finalise its receipt, and resume reconciles a completed
                # receipt without dispatching. Let it land. Nothing new can be
                # bought: the next reservation is fenced on this claim
                # (call_recorder._insert_pending) and stops the run there, as
                # does the next stage boundary (report).
                logger.warning(
                    "plan_job_lost_ownership_call_in_flight_kept job_id=%s calls=%d",
                    job_id,
                    calls_in_flight(job_id),
                )
                return
            # Stop the generation too, not just the beat. `report()` only
            # reaches this conclusion at a stage boundary, and a single
            # frontier-tier authoring call can run for minutes between two of
            # them -- all of it billed for a plan this process may no longer
            # write.
            target = owner if owner is not None else _TASK_BY_JOB.get(job_id)
            if target is not None and not target.done():
                _CANCEL_REASON[job_id] = "ownership_lost"
                target.cancel()
                logger.warning("generation_abandoned_ownership_lost job_id=%s", job_id)
            return


def _durable_payload(job_id: str) -> dict[str, Any]:
    """The request payload of the one job about to start: one column, one row."""
    from app.models.plan_generation_job import PlanGenerationJob

    with SessionLocal() as db:
        value = (
            db.query(PlanGenerationJob.request_payload)
            .filter(PlanGenerationJob.id == job_id)
            .scalar()
        )
    return dict(value or {})


def _submission_deadline(job_id: str):
    from app.features.plan_generation.infrastructure.job_deadline import deadline_for_row
    from app.models.plan_generation_job import PlanGenerationJob
    with SessionLocal() as db:
        row = db.query(PlanGenerationJob.generation_deadline_at, PlanGenerationJob.created_at).filter(
            PlanGenerationJob.id == job_id).one()
        return deadline_for_row(row)


def _expire_submission(job_id: str) -> None:
    from app.features.plan_generation.infrastructure.job_deadline import expire_due_jobs
    with SessionLocal() as db:
        expire_due_jobs(db, job_id=job_id)
        db.commit()


_PAYLOAD_UNREADABLE = "JOB_PAYLOAD_UNREADABLE"


async def _hold_unreadable_request(job_id: str, exc: BaseException) -> None:
    """A queued job whose stored request this build cannot read: held, never failed.

    NEVER-FAIL d29 (owner 2026-10-04: "The only stops are the doctor's own
    cancel or reject"). The request is the doctor's case and it is still on the
    row; what cannot read it is this deployment: a PHI key generation that was
    rotated out (EncryptedJSON raises on a row written under a key the ring no
    longer holds) or a worker build that cannot parse what another build wrote.
    Both are an operator's repair. Failing the job lost the doctor's case for
    good; it now waits `queued`, unclaimed, attempt count untouched, on the
    bounded backoff (15 s doubling to 300 s, nothing is bought), with an
    operator alert at every wait (OPERATOR_HOLD_CODES), and runs as soon as a
    worker can read it. The doctor's cancel ends it. Nothing of the request is
    logged: codes, ids and the exception class only.
    """
    await _hold_for_operator(job_id, exc, cause=_PAYLOAD_UNREADABLE, error=type(exc).__name__)


_VERSION_UNSUPPORTED = "JOB_VERSION_UNSUPPORTED"


def _newer_request(exc: BaseException) -> bool:
    """Whether a refused request differs from this build only by extra fields."""
    errors = getattr(exc, "errors", None)
    try:
        listed = errors() if callable(errors) else []
    except Exception:  # noqa: BLE001
        return False
    return bool(listed) and all(e.get("type") == "extra_forbidden" for e in listed)


async def _hold_unrunnable_request(job_id: str, exc: BaseException) -> None:
    """A queued job whose request this build cannot run, left unclaimed.

    A request a NEWER build wrote (NEVER-FAIL e10) is not failed: it waits
    `queued`, unclaimed and with its attempt count untouched, so the newer
    build's worker claims it after the backoff; the operator is alerted that an
    older worker is still polling. Any other request this build cannot parse is
    held the same way (d29, `_hold_unreadable_request`): never failed.
    """
    if _newer_request(exc):
        errors = getattr(exc, "errors", None)
        await _hold_for_operator(
            job_id,
            exc,
            cause=_VERSION_UNSUPPORTED,
            # A count, never a field name or value from the request.
            unknown_fields=len(errors()) if callable(errors) else 0,
        )
        return
    await _hold_unreadable_request(job_id, exc)


async def _hold_for_operator(job_id: str, exc: BaseException, *, cause: str, **fields: Any) -> None:
    """Hold an unclaimed queued job for an operator's repair, and alert.

    The row waits `queued` with progress step `waiting_for_ai_service` and one
    wait event naming `cause`; the dispatcher claims it again after the backoff
    (ai_service_wait.not_yet_due). Its request is never decrypted here.
    """
    from app.features.plan_generation.jobs.ai_service_wait import consecutive_waits, move_to_waiting
    from app.models.plan_generation_job import PlanGenerationJob

    def hold() -> int | None:
        db = SessionLocal()
        try:
            moved = move_to_waiting(
                db,
                job_id=job_id,
                code=cause,
                from_statuses=("queued",),
                guard=(PlanGenerationJob.worker_id.is_(None),),
            )
            return consecutive_waits(db, job_id) if moved else None
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    wait = await db_in_thread(hold)
    if wait is None:
        return  # the row moved on: claimed, cancelled or terminal
    from app.features.plan_generation.application.operator_alert import operator_alert

    operator_alert("GENERATION_HELD_FOR_OPERATOR", job_id=job_id, cause=cause, wait=wait, **fields)


from app.core.database_metrics import observe_database_operation


@observe_database_operation("generation")
async def _run_job(*, job_id: str, payload: dict[str, Any] | None = None) -> None:
    if payload is None:
        try:
            payload = await db_in_thread(lambda: _durable_payload(job_id))
        except SQLAlchemyError:
            # The database, not the row: a driver error, a pool checkout
            # timeout, a pending rollback. Left queued, and the next idle poll
            # tries again; failing it would end a doctor's job over a blip. An
            # undecryptable row raises from the column type, not as this.
            raise
        except Exception as exc:  # noqa: BLE001 - d29: held for the operator, never failed
            await _hold_unreadable_request(job_id, exc)
            return
    from app.features.plan_generation.application.dispatch_budget import submission_deadline_monotonic, monotonic as generation_monotonic
    # Durable routing metadata is authoritative even if a caller supplied a
    # stale payload. Invalid/missing encrypted metadata cannot renew this clock.
    deadline_at = await db_in_thread(lambda: _submission_deadline(job_id))
    payload = {**payload, "generation_deadline_at": deadline_at.isoformat()}
    submission_deadline = submission_deadline_monotonic(deadline_at)
    if submission_deadline <= generation_monotonic():
        await db_in_thread(lambda: _expire_submission(job_id))
        return
    # v1.1 Wave B: one span per generation attempt, carrying ONLY the opaque
    # business identity (generation_id, language). All other attributes are
    # dropped by the allowlist processor in app/core/telemetry.py, so this can
    # never grow into a clinical-payload export path.
    from app.core.telemetry import generation_span

    # POP, not get: GeneratePlanCommand is extra="forbid", so the transport
    # key must never reach model_validate — with .get() every generation
    # would fail command validation (caught by inspection before shipping).
    _carrier = payload.pop("__trace_context", None)
    # THE REQUEST IS READ BEFORE THE CLAIM (ledger OM-13, decision CS-6).
    # Validated only after `mark_running`, a request this build cannot read
    # -- above all one enqueued by a NEWER build, whose extra fields the
    # command forbids -- consumed a claim and ended UNEXPECTED_ERROR, which no
    # retry admits, and every Retry burned another claim the same way.
    # Refused here, unclaimed: nothing is judged or bought, and a request from
    # a newer build fails closed with a transient code its own build retries.
    try:
        GeneratePlanCommand.model_validate(payload)
    except Exception as exc:  # noqa: BLE001 - pydantic ValidationError and its kin
        await _hold_unrunnable_request(job_id, exc)
        return
    with generation_span(
        job_id,
        payload.get("output_language"),
        carrier=_carrier,
    ):
        try:
            # Encloses provider setup, pipeline, localization, audit and result
            # persistence. Cleanup may outlive cancellation; publication cannot.
            async with asyncio.timeout(max(0.0, submission_deadline - generation_monotonic())):
                await _run_job_inner(job_id=job_id, payload=payload)
        except TimeoutError:
            await db_in_thread(lambda: _expire_submission(job_id))


def _primary_leg_exception_name(exc: BaseException) -> str | None:
    """Name of the exception the FIRST provider leg raised, if the chain said.

    `FallbackLLMProvider` formats "Legs: <provider>: <ExcName>: <detail> || ...".
    Nested chains append, so the first entry is always the outermost primary —
    the provider that would normally have served the request.
    """
    match = re.search(r"Legs:\s*[^:|]+:\s*([A-Za-z_][A-Za-z0-9_.]*)", str(exc))
    return match.group(1) if match else None


def _primary_leg_text(exc: BaseException) -> str | None:
    """The first leg's own entry in a chain's `Legs:` message, up to the next leg."""
    match = re.search(r"Legs:\s*(.*?)(?:\s*\|\|\s*|$)", str(exc), flags=re.DOTALL)
    return match.group(1) if match else None


def _record_terminal_failure(*, job_id: str, code: str, exc: BaseException | None = None) -> None:
    """Make a failed clinical generation visible to alerting.

    MEASURED on production Application Insights, 12 hours of live traffic during
    which generations were observed failing with PROVIDER_RATE_LIMIT,
    PROVIDER_TIMEOUT, CLAIM_EVIDENCE_BLOCKED, UNEXPECTED_ERROR and
    SAFETY_INTERPRETATION_BLOCKED:

        INFO      22,485
        WARNING       14
        ERROR          0
        exceptions     0   (24h)

    Every terminal failure was logged at INFO or WARNING and nothing was
    recorded on the span, so a failed generation produced NO alertable signal.
    An Azure alert rule on `exceptions`, or on ERROR severity, could never fire,
    and the evidence was buried in twenty-two thousand INFO traces. Nobody would
    learn that a clinic's generations were failing except by a doctor
    complaining.

    This does not change control flow or what the doctor sees. It emits the one
    signal an operator can actually watch: an ERROR-severity trace carrying the
    failure code, and -- when telemetry is active -- an exception on the current
    span so it reaches the `exceptions` table.

    Deliberately best-effort: observability must never be able to convert a
    handled failure into an unhandled one.
    """
    try:
        logger.error(
            "plan_generation_terminal_failure job_id=%s code=%s exc=%s",
            job_id,
            code,
            type(exc).__name__ if exc is not None else "none",
        )
    except Exception:  # noqa: BLE001
        pass
    if exc is None:
        return
    try:
        from opentelemetry import trace as _otel_trace

        span = _otel_trace.get_current_span()
        if span is not None and span.is_recording():
            # OTel formats exception messages/tracebacks into exported data.
            # The raw object may echo clinical input; retain it only encrypted.
            span.record_exception(RuntimeError(_cause_chain(exc)))
            span.set_attribute("generation.failure_code", code)
            span.set_attribute("generation.failure_type", type(exc).__name__)
    except Exception:  # noqa: BLE001 - telemetry absent or disabled
        pass


def _classify_provider_cause(exc: BaseException) -> tuple[str | None, str | None]:
    """Map a wrapped provider failure to its v1.1 §13 code via the cause chain.

    Walks __cause__/__context__ (bounded) for the first provider-shaped
    exception — SDK/transport module or a status_code attribute — and returns
    (code, message) or (None, None) when none exists.
    """
    try:
        from app.services.llm_error_classifier import (
            ProviderFailureKind,
            classify_provider_failure,
        )

        # THE PRIMARY LEG DECIDES, WHEN THE CHAIN NAMED ONE.
        #
        # `FallbackLLMProvider` now records every leg it tried in the message
        # ("Legs: openai: TimeoutError: ... || anthropic: ..."). The cause chain
        # below can only reach the LAST leg, and it additionally skips any
        # failure that is not "provider-shaped" — a bare TimeoutError has no
        # status_code and comes from asyncio, so it is invisible to that walk.
        #
        # The result was a wrong answer given confidently. Live job 4c1dbf58:
        #
        #     openai    TimeoutError: exceeded per-call deadline of 300s
        #     anthropic BadRequestError 400 "credit balance is too low"
        #     gemini    429 "You exceeded your current quota"
        #
        # and the job was stored as PROVIDER_RATE_LIMIT — "may be retried
        # later". The funded provider had TIMED OUT on an oversized case;
        # retrying would time out again, forever. The primary leg is the one
        # that would normally serve the request, so its failure is the one the
        # code must describe.
        primary = _primary_leg_exception_name(exc)
        if primary in ("TimeoutError", "asyncio.TimeoutError", "ReadTimeout"):
            return (
                "PROVIDER_TIMEOUT",
                "The generation provider did not respond within its per-call "
                "deadline. This case may be too large for the current budget; "
                "retrying unchanged is unlikely to help.",
            )
        # A PRIMARY LEG THAT RAN OUT OF ROOM IS NOT A RATE LIMIT EITHER.
        #
        # Same shape as the timeout case above, and found the same way. Live
        # job 05dae346 (2026-09-02) stored PROVIDER_RATE_LIMIT -- "may be
        # retried later" -- when the chain actually read:
        #
        #   openai     ToolCallMissingError: exhausted its reasoning-inclusive
        #              24576-token ceiling for 'submit_claim_corrections'
        #   anthropic  credit balance is too low
        #   gemini     429 RESOURCE_EXHAUSTED
        #
        # The primary did not decline to answer; it ran out of output budget
        # mid-answer. The 429 came from two unfunded fallbacks that will never
        # serve this request, and it won the label. Telling the doctor to retry
        # later guarantees an identical failure, because nothing about waiting
        # changes a token ceiling.
        if primary == "DegenerateOutputError":
            # Checked before its ToolCallMissingError parent's branch: the
            # provider's answer degenerated into an endless whitespace run and
            # the stream was aborted. Not truncation and not a vague outage.
            from app.features.plan_generation.application.technical_failure import MESSAGES

            return ("LLM_DEGENERATE_OUTPUT", MESSAGES["LLM_DEGENERATE_OUTPUT"])
        if primary in ("ToolCallMissingError", "OutputBudgetExhausted"):
            # v1.1 §13 SEPARATES these, and the distinction decides the remedy.
            #
            # "the model returned no tool call at all" is a protocol/schema
            # failure -- the same request may well succeed on a retry.
            # "the model ran out of output budget MID-ANSWER" is truncation:
            # retrying identical fails identically, and only a smaller case or
            # a larger budget changes it. Collapsing both into
            # TOOL_CALL_MISSING told the doctor the wrong thing for one of them.
            #
            # Live evidence for the truncation half, job 05dae346 (2026-09-02):
            #   openai: ToolCallMissingError: OpenAI Responses API exhausted its
            #   reasoning-inclusive 24576-token ceiling for
            #   'submit_claim_corrections'
            text = str(exc).lower()
            if "exhaust" in text or "ceiling" in text or "max_output_tokens" in text:
                return (
                    "LLM_TRUNCATED",
                    "The generation provider ran out of output budget before it "
                    "finished this step. Retrying unchanged will fail the same "
                    "way; a smaller case, or a larger budget for this stage, is "
                    "what changes the outcome.",
                )
            return (
                "TOOL_CALL_MISSING",
                "The generation provider returned no structured result for this "
                "step. This is usually transient and a retry is reasonable.",
            )

        # THE PRIMARY LEG DECIDES THE ACCOUNT QUESTION TOO. A chain reaches its
        # LAST leg through __cause__, and an unfunded fallback must not label a
        # failure its funded, merely busy primary would have served a minute
        # later; an unfunded PRIMARY is a billing failure whatever the fallbacks
        # said (staging and production shared an empty OpenAI account,
        # 2026-10-01: "You have no credits remaining").
        primary_text = _primary_leg_text(exc)
        if primary_text is not None:
            from app.services.llm_error_classifier import text_says_cannot_pay

            if text_says_cannot_pay(primary_text):
                return (
                    "PROVIDER_QUOTA_EXHAUSTED",
                    "A generation provider account is unavailable "
                    "(credit/quota/authentication). Check provider billing.",
                )
            if primary == "RateLimitError":
                return (
                    "PROVIDER_RATE_LIMIT",
                    "Generation providers are rate-limited; the request may be "
                    "retried later.",
                )

        seen: set[int] = set()
        cur: BaseException | None = exc
        for _ in range(8):
            if cur is None or id(cur) in seen:
                break
            seen.add(id(cur))
            mod = type(cur).__module__ or ""
            shaped = getattr(cur, "status_code", None) is not None or mod.startswith(
                ("openai", "anthropic", "google", "httpx", "httpcore")
            )
            if shaped:
                disp = classify_provider_failure(cur)
                status = getattr(disp, "status", None)
                if disp.kind is ProviderFailureKind.ACCOUNT_UNAVAILABLE:
                    from app.services.llm_error_classifier import account_cannot_pay

                    return (
                        "PROVIDER_QUOTA_EXHAUSTED" if account_cannot_pay(cur, structured_only=True)
                        else "PROVIDER_AUTH_FAILURE",
                        "A generation provider account is unavailable "
                        "(credit/quota/authentication). Check provider billing.",
                    )
                if disp.kind is ProviderFailureKind.TRANSIENT_UNAVAILABLE:
                    if status == 429:
                        return (
                            "PROVIDER_RATE_LIMIT",
                            "Generation providers are rate-limited or out of "
                            "quota; the request may be retried later.",
                        )
                    if isinstance(status, int) and 500 <= status < 600:
                        return (
                            "PROVIDER_5XX",
                            "A generation provider returned a server error; "
                            "the request may be retried.",
                        )
                    return (
                        "PROVIDER_TIMEOUT",
                        "Generation providers timed out; the request may be retried.",
                    )
                if disp.kind is ProviderFailureKind.CAPABILITY_UNAVAILABLE:
                    return (
                        "PROVIDER_REQUEST_INVALID",
                        "No configured provider supports this request shape.",
                    )
                return (None, None)
            cur = cur.__cause__ or cur.__context__
    except Exception:  # noqa: BLE001 — classification must never mask failure
        pass
    return (None, None)


def _released(db: Any, read: Any) -> Any:
    """Run one read on the job session and end its transaction.

    A generation holds this session for minutes. A read that left its
    transaction open pinned one pooled connection idle in transaction across
    the next provider call (review F2).
    """
    try:
        return read()
    finally:
        db.rollback()


async def _claimed_attempt_no(db: Any, job_id: str) -> int:
    """Which attempt of this job the claim that just succeeded is.

    `attempt_count` is incremented BY the claim (`job_repo.mark_running`), so
    the job row is the only thing that knows the answer. It used to be read as
    `payload["attempt_count"]` — a key the API request body has never carried
    (`routes.py` builds twelve clinical fields and a trace carrier, nothing
    else) — so `int(None or 0) + 1` evaluated to 1 on every attempt of every
    job. Two attempts of one job then collided on
    `ix_plan_calls_job_attempt_index (job_id, attempt_no, call_index)` and on
    the replay key, `scripts/export_generation_replay.py` interleaved them into
    a single fixture, and `partial_self_report` published `attempt_count: null`
    on every failure.

    Read AFTER the claim commits, which is when the answer exists and when
    nothing can change it: the claim stamps `heartbeat_at = now`, and every
    requeue path requires a stale beat first.

    Best-effort by the same contract as the ledger it feeds — a ledger read may
    never fail a clinical generation — but never silent: a read that cannot
    answer says so, and says what it wrote instead.
    """
    from app.models.plan_generation_job import PlanGenerationJob

    def _read() -> int | None:
        value = _released(
            db,
            lambda: (
                db.query(PlanGenerationJob.attempt_count)
                .filter(PlanGenerationJob.id == job_id)
                .scalar()
            ),
        )
        return int(value) if value else None

    try:
        attempt_no = await db_in_thread(_read)
    except Exception:
        logger.warning("plan_job_attempt_no_read_failed job_id=%s", job_id, exc_info=True)
        attempt_no = None
    if attempt_no is None:
        logger.warning(
            "plan_job_attempt_no_unknown job_id=%s - call ledger rows will read attempt_no=1",
            job_id,
        )
        return 1
    return attempt_no


async def _attempt_call_floor(db: Any, job_id: str) -> int:
    """The call floor of the job's latest wait for the AI service (0: none).

    An unreadable floor is 0, which counts EVERY request of the job against the
    cap: the conservative direction, never a larger budget.
    """
    from app.features.plan_generation.jobs.ai_service_wait import latest_wait_floor

    try:
        return int(await db_in_thread(lambda: _released(db, lambda: latest_wait_floor(db, job_id))))
    except Exception:  # noqa: BLE001 - counting from 0 is the stricter cap
        logger.warning("plan_job_wait_floor_unreadable job_id=%s - counting every request", job_id)
        return 0


async def _prior_physical_calls(db: Any, job_id: str, attempt_no: int | None = None) -> int:
    """Count all durable job requests that may have reached the provider;
    restart and service waits never reset the quota.

    The same predicate as the recorder's (call_ledger.possibly_sent): a pending
    row a dead earlier attempt never reserved was never sent, and counting it
    here while the recorder re-bought its stage refused the job's last call.
    """
    from app.features.plan_generation.application.call_ledger import (
        NEVER_SENT_OUTCOMES,
        possibly_sent,
    )
    from app.models.plan_generation_call import PlanGenerationCall

    def _count() -> int:
        rows = (
            db.query(PlanGenerationCall)
            .filter(
                PlanGenerationCall.job_id == job_id,
                PlanGenerationCall.refresh_id.is_(None),
                PlanGenerationCall.outcome.notin_(NEVER_SENT_OUTCOMES),
            )
            .all()
        )
        return sum(1 for row in rows if possibly_sent(row, attempt_no))

    def _read() -> int:
        return int(_released(db, _count) or 0)

    # Fails closed (review M1): a read that counted 0 let a re-claim dispatch
    # past the cap. An outage is waited out; then the job ends
    # DATABASE_UNAVAILABLE, which a retry admits.
    return await retry_db_outage(lambda: db_in_thread(_read), label="plan_job_prior_calls")


async def _prior_presentation_usage(db: Any, job_id: str) -> dict[str, Any]:
    from app.features.plan_generation.application.call_ledger import NEVER_SENT_OUTCOMES
    from app.features.plan_generation.application.dispatch_budget import PRESENTATION_STAGES
    from app.models.plan_generation_call import PlanGenerationCall
    def read():
        rows = db.query(PlanGenerationCall.stage, PlanGenerationCall.outcome).filter(
            PlanGenerationCall.job_id == job_id,
            PlanGenerationCall.refresh_id.is_(None),
            PlanGenerationCall.stage.in_(PRESENTATION_STAGES),
            PlanGenerationCall.outcome.notin_(NEVER_SENT_OUTCOMES),
        ).all()
        return {"counts": {stage: sum(r.stage == stage for r in rows) for stage in PRESENTATION_STAGES},
                "completed": [r.stage for r in rows if r.outcome == "completed"]}
    return await retry_db_outage(lambda: db_in_thread(lambda: _released(db, read)), label="plan_job_presentation_calls")


def _job_stage_contract(payload: Any):
    """THE JOB'S stage contract (generation_strategy.contract_for of its strategy):
    the ledger is opened with it so the in-memory precheck and the durable leaf
    read one source. The request payload IS the identity: the job row's
    `generation_strategy` column is written from it at enqueue
    (job_repo.enqueue, `request_payload.get("generation_strategy")`), so the two
    cannot disagree; a payload naming none is the production contract."""
    from app.features.plan_generation.application.generation_strategy import contract_for

    strategy = payload.get("generation_strategy") if isinstance(payload, dict) else getattr(payload, "generation_strategy", None)
    return contract_for(strategy)



def _canonical_usage_if_claim_current(db: Any, *, job_id: str) -> dict[str, int]:
    """Replay the call ledger into canonical usage rows, only while this claim owns the job.

    A displaced claim writes no usage rows (P2-T4 Done-when); the owner's own
    replay covers every call row. statuses=None admits the terminal state this
    claim wrote itself.
    """
    from app.features.plan_generation.infrastructure.usage_reconciliation import (
        reconcile_canonical_job_usage,
    )

    if isinstance(db, Session) and not claim_is_current(db, job_id=job_id, statuses=None):
        db.rollback()
        logger.warning("plan_v2_usage_replay_fenced_out job_id=%s", job_id)
        return {"linked_calls": 0, "legacy_ambiguous_calls": 0}
    return reconcile_canonical_job_usage(db, job_id=job_id)


PATIENT_UNAVAILABLE_FINDING = "PLAN_PATIENT_UNAVAILABLE"
PATIENT_UNAVAILABLE_ESCALATION = "plan_patient_unavailable"


def _kept_unlinked(outcome: GenerationOutcome, language: str) -> GenerationOutcome:
    """The paid plan, linked to no patient, with Doctor Attention (NEVER-FAIL d30).

    No identity is shown (the record is gone), the 4-language finding says why,
    and the escalation raises it on the doctor's screen. Approval cannot write
    it to a patient the clinic no longer holds (plan_writer resolves the patient
    from the job row), so nothing reaches anybody unlinked.
    """
    from dataclasses import replace

    from app.features.plan_generation.application.candidate_runner import c4_findings

    outcome.plan.plan_metadata.patient_id = ""
    outcome.plan.plan_metadata.patient_name = ""
    known = {finding.code for finding in outcome.plan.findings or []}
    if PATIENT_UNAVAILABLE_FINDING not in known:
        outcome.plan.findings = list(outcome.plan.findings or []) + c4_findings(
            [
                {
                    "kind": PATIENT_UNAVAILABLE_FINDING,
                    "outcome": "DOCTOR_ATTENTION",
                    "detail": "The patient record is no longer available in this clinic.",
                }
            ],
            language,
        )
    reasons = [
        reason
        for reason in list(outcome.escalation_reasons or [])
        if not (isinstance(reason, dict) and reason.get("code") == PATIENT_UNAVAILABLE_ESCALATION)
    ]
    reasons.append({"code": PATIENT_UNAVAILABLE_ESCALATION, "count": 1})
    return replace(outcome, escalation_level="escalated", escalation_reasons=reasons)


def _partial_stage_observations(marks: list[tuple[str, float]], now: float) -> dict[str, Any]:
    """Entry marks prove observed work and elapsed time, never completion."""
    timings: dict[str, int] = {}
    for index, (name, mark) in enumerate(marks):
        end = marks[index + 1][1] if index + 1 < len(marks) else now
        timings[name] = timings.get(name, 0) + max(0, round((end - mark) * 1000))
    return {
        "reached_stage": marks[-1][0] if marks else "",
        "stages_started": [name for name, _ in marks],
        "stage_timings_ms": timings,
    }


async def _run_job_inner(*, job_id: str, payload: dict[str, Any]) -> None:
    # Settings load + command validation are INSIDE the try below, not before it.
    # Anything that can raise between scheduling and `mark_running` (a
    # PlanV2Settings ValidationError from a bad env, a malformed payload) MUST
    # transition the job to `failed` — never leave it orphaned in `queued` with
    # the asyncio task dead and no error surfaced to the doctor.
    timeout_s: int | None = None
    candidate_wall_budget_limited = False

    db = SessionLocal()
    job_repo: JobRepo = SqlJobRepo(db)
    heartbeat: asyncio.Task | None = None
    # Task-scoped, so concurrent jobs never accumulate into each other.
    spend_ledger.begin()
    # The write-ahead call ledger opens AFTER the claim, because only the claim
    # knows which attempt this is — see `_claimed_attempt_no`. Nothing between
    # here and there issues a provider call, so no call can escape the ledger.
    _attempt_no = 1
    _clinic_token: Any = None
    _succeeded = False
    # True once THIS process won the claim. A loser of the two-worker race ran
    # nothing, so it has no attempt whose condition it could state.
    _claimed_this_attempt = False
    _doctor_id: Any = None
    _clinic_id: Any = None
    _patient_id: Any = None

    # THE RUN MUST STATE ITS OWN CONDITION EVEN WHEN IT FAILS.
    #
    # `_self_check` is reachable only through `_outcome_to_result`, which is
    # called only on the mark_succeeded path — so it ran on 16 of 74 jobs and
    # NEVER on the 28 failed or 30 needs_clinician_input ones. The one
    # failure it guards against (a JOB_TIMEOUT under a budget sized for a
    # model that is not serving requests) can therefore never trigger it,
    # and it is the same reason production failures carry no stage timings
    # or cost attribution: `__meta` is built from an outcome a failed run
    # never produces.
    #
    # These marks are recorded as the run progresses, so a terminal path
    # that has no outcome can still say how far it got and how long each
    # stage took. PHI-free: stage names and elapsed milliseconds only.
    stage_marks: list[tuple[str, float]] = []

    async def report(step: str, *, preceding_stopped: bool = False) -> None:
        stage_marks.append((step, time.monotonic()))
        try:
            # Only a stop passes the flag (older repositories keep their signature).
            still_running = await job_repo.update_progress(
                job_id=job_id, step=step, **({"preceding_stopped": True} if preceding_stopped else {})
            )
        except Exception:
            logger.exception("progress_update_failed job_id=%s", job_id)
            return
        # `is False`, not falsy: only a definitive "this row is not running"
        # stops the work. An implementation that returns None is ambiguous, and
        # killing a healthy generation on ambiguity is a worse failure than
        # letting one cancelled job run to its next stage boundary.
        if still_running is False:
            # The row is no longer ours to advance -- a doctor cancelled, a
            # reaper requeued this job, or another worker has re-claimed it and
            # we are the displaced one. Continuing would burn frontier-rate
            # tokens to produce a plan whose terminal write is already fenced
            # out, and would overwrite the live owner's stage on the doctor's
            # screen. Stop at the stage boundary instead.
            logger.info("generation_stopped_row_not_running job_id=%s step=%s", job_id, step)
            _CANCEL_REASON[job_id] = "row_not_running"
            raise asyncio.CancelledError(f"job {job_id} is no longer running")

    def partial_self_report(failure_code: str, failure_stage: str) -> dict[str, Any]:
        """What the run can state about itself without an outcome."""
        observed = _partial_stage_observations(stage_marks, time.monotonic())
        return {
            "contract_version": "partial-self-report/1.0.0",
            "reached_stage": observed["reached_stage"],
            "stages_started": observed["stages_started"],
            # Durable logical-layer/checkpoint evidence lives in its own trace.
            # Starting a later step or repeating one is not completion proof.
            "stages_completed": [],
            "completion_evidence": "not_available_in_partial_report",
            "stage_timings_ms": observed["stage_timings_ms"],
            "failure_code": failure_code,
            "failure_stage": failure_stage,
            # `payload`, not a DB row: this runs on the failure path, where
            # the session may already be unusable, and a self-report that
            # queries the database can fail and swallow the real error.
            # (It previously read a name, `record`, that is not defined in
            # this function at all -- an unconditional NameError that took
            # out the very handler meant to mark the job failed.)
            #
            # It also read `payload["attempt_count"]`, which no payload has ever
            # carried, so every failed job published `attempt_count: null` and
            # the forensic self-report could not say which attempt died. This is
            # the number the claim produced.
            "attempt_count": _attempt_no,
        }

    async def wait_instead_of_failing(code: str | None, exc: BaseException | None = None) -> bool:
        """NOTHING TRANSIENT IS FAILED (owner decisions D-1, NEVER-FAIL-TRANSIENT).

        A cause outside the case and outside this code - the AI provider, the
        attempt clock, a source, the database, a restart - returns the job to
        the queue waiting for the AI service (ai_service_wait.move_to_waiting):
        no terminal state, no failure audit, a backoff, and a next attempt that
        replays every completed paid call. True when the job is waiting.
        """
        from app.features.plan_generation.jobs.ai_service_wait import is_transient

        if not is_transient(code, exc):
            return False
        waiter = getattr(job_repo, "wait_for_ai_service", None)
        if waiter is None:
            return False
        try:
            moved = await waiter(job_id=job_id, code=str(code))
        except Exception:  # noqa: BLE001 - the terminal path below still runs
            logger.exception("plan_job_wait_transition_failed job_id=%s code=%s", job_id, code)
            return False
        if moved:
            _DISPATCH_WAKE.set()
        return bool(moved)

    async def hold_for_operator(code: str | None, exc: BaseException | None = None) -> bool:
        """NOTHING AN OPERATOR MUST REPAIR IS FAILED EITHER (NEVER-FAIL d28, e5,
        e6, e7, e12). The job waits exactly as for a transient cause (same
        bounded backoff, per-attempt bounds and spend reservation) and an
        operator alert names the cause: at every wait for a configuration
        cause, from the sixth consecutive wait for an internal one
        (ai_service_wait.operator_alert_threshold). True when the job is waiting.
        """
        from app.features.plan_generation.jobs.ai_service_wait import (
            consecutive_waits,
            operator_alert_threshold,
        )

        from app.features.plan_generation.application.technical_failure import (
            first_permission_diagnostic,
        )

        from app.features.plan_generation.jobs.ai_service_wait import stop_alert_code

        stop_alert = stop_alert_code(code)
        if stop_alert is not None:
            # OWNER CONTRACT (2026-10-10): a cause no wait can heal (no credit,
            # a refused key, an invalid model, a job-level permission refusal)
            # stops NOW - no hold, no backoff loop spending the deadline
            # (staging bbc6df55: four waits, ~105 s). The caller persists the
            # terminal failure; the operator is alerted once, with what to fix.
            from app.features.plan_generation.application.operator_alert import operator_alert

            authority = first_permission_diagnostic(exc)
            operator_alert(
                stop_alert,
                job_id=job_id,
                cause=str(code),
                **(
                    {"refused_at": authority["refused_at"], "source": authority["source"],
                     "reasons": tuple(authority["reasons"])}
                    if authority else {}
                ),
            )
            return False
        threshold = operator_alert_threshold(code)
        waiter = getattr(job_repo, "wait_for_ai_service", None)
        if threshold is None or waiter is None:
            return False
        # The refused authority's exact codes (which source, which reasons,
        # which check): stored on the wait event and named in the alert, so
        # the operator can repair the hold (staging 05d9d0e9, 2026-10-09).
        authority = first_permission_diagnostic(exc)
        try:
            moved = await waiter(
                job_id=job_id, code=str(code), **({"authority": authority} if authority else {})
            )
        except Exception:  # noqa: BLE001 - the terminal path below still runs
            logger.exception("plan_job_wait_transition_failed job_id=%s code=%s", job_id, code)
            return False
        if not moved:
            return False
        try:
            wait = int(await db_in_thread(lambda: consecutive_waits(db, job_id)))
        except Exception:  # noqa: BLE001 - an unknown count alerts rather than hides
            wait = None
        if wait is None or wait >= threshold:
            from app.features.plan_generation.application.operator_alert import operator_alert

            operator_alert(
                "GENERATION_HELD_FOR_OPERATOR",
                job_id=job_id,
                cause=str(code),
                wait=wait,
                **(
                    {
                        "refused_at": authority["refused_at"],
                        "source": authority["source"],
                        "reasons": tuple(authority["reasons"]),
                    }
                    if authority
                    else {}
                ),
            )
        return True

    try:
        # CLAIM the job, and act on whether we got it. An unclaimed job means it
        # was cancelled, or another process (overlapped container recycle) is
        # already generating it. Running anyway would bill a second full Opus
        # generation for one job and race two writers onto one result row.
        # The claim writes no step: the requeue's lifecycle step stands until
        # the pipeline's first report (C3; the retry reset keys on it).
        claimed = await job_repo.mark_running(job_id=job_id, worker_id=get_worker_id())
        if not claimed:
            logger.warning(
                "plan_job_claim_lost job_id=%s worker=%s — another owner or a "
                "terminal state; not generating",
                job_id,
                get_worker_id(),
            )
            return
        _claimed_this_attempt = True

        # The claim is what created this attempt, so it is what names it. Opened
        # here rather than before the claim so the number is the row's, not a
        # payload key's.
        _attempt_no = getattr(job_repo, "claimed_attempt", None) or await _claimed_attempt_no(
            db, job_id
        )
        # The job row's strategy names the stages this ledger admits (and their
        # count); the precheck and the recording leaf then agree by construction.
        _stage_contract = _job_stage_contract(payload)

        call_ledger.begin(
            job_id,
            _attempt_no,
            prior_physical_calls=await _prior_physical_calls(db, job_id, _attempt_no),
            presentation_usage=await _prior_presentation_usage(db, job_id),
            physical_call_cap=_stage_contract.physical_call_cap,
            generation_stages=_stage_contract.stages,
            # The cap bounds this attempt chain, not the job's life: requests
            # before the latest wait are not counted again (NEVER-FAIL-TRANSIENT).
            call_floor=await _attempt_call_floor(db, job_id),
        )

        # The beat is handed THIS task so it can abandon the run outright when
        # the claim is lost — see _heartbeat_loop. Passed explicitly rather than
        # looked up in _TASK_BY_JOB so it also works for a job started outside
        # the dispatcher (restart recovery, tests).
        heartbeat = asyncio.create_task(_heartbeat_loop(job_id, asyncio.current_task()))

        try:
            settings = get_plan_v2_settings()
        except Exception as exc:  # noqa: BLE001 - e12: never the doctor's failure
            # The message can quote an environment value: the code only.
            raise DomainError(
                "The generation settings could not be loaded.", code="SETTINGS_UNAVAILABLE"
            ) from exc
        cmd = GeneratePlanCommand.model_validate(payload)
        from app.features.plan_generation.application.generation_strategy import (
            DEFAULT_STRATEGY, StrategyNotAuthorized, allowed_experiment_patients, resolve_strategy,
        )
        if cmd.generation_strategy != DEFAULT_STRATEGY:
            # Admission is not a permanent experiment grant. Re-read the row's
            # identity before processing its case; a stale caller payload cannot
            # replace the patient, tenant or strategy of the durable job.
            from app.models.plan_generation_job import PlanGenerationJob
            from app.core.deployment_class import deployment_class
            from app.features.plan_generation.domain.errors import TenancyViolation

            identity = await db_in_thread(lambda: _released(db, lambda: db.query(
                PlanGenerationJob.generation_strategy, PlanGenerationJob.patient_id,
                PlanGenerationJob.doctor_id, PlanGenerationJob.clinic_id,
            ).filter(PlanGenerationJob.id == job_id).first()))
            if (identity is None or identity.patient_id != cmd.patient_id
                    or identity.doctor_id != cmd.doctor_id or identity.clinic_id != cmd.clinic_id
                    or (identity.generation_strategy or DEFAULT_STRATEGY) != cmd.generation_strategy):
                raise TenancyViolation("The experimental request does not match its durable job identity.")
            try:
                resolve_strategy(identity.generation_strategy, patient_id=identity.patient_id,
                    deployment=deployment_class(),
                    allowed_patients=allowed_experiment_patients(settings.PLAN_GENERATION_EXPERIMENT_PATIENT_IDS))
            except StrategyNotAuthorized as refused:
                raise TenancyViolation("The experiment is not authorized for this job's patient on this deployment.") from refused
        # A SNAPSHOT THAT DOES NOT VERIFY STOPS THE JOB (ROOT W-5, 2026-10-11),
        # here, once, before anything reads it and before any provider request.
        # `snapshot_sources` refuses a snapshot that names other owners, whose
        # fingerprint does not match, or whose source mapping is invalid, and
        # alerts the operator (TENANCY_VIOLATION). NEVER-FAIL d32 (b9d509f) had
        # turned that refusal into "snapshot dropped, plan generated from the
        # submitted case with a finding": a security gate became a doctor task.
        # The TenancyViolation now reaches the typed DomainError handler: the
        # job ends `failed`, TENANCY_VIOLATION, failure_class data. HX F-G14:
        # the sources are handed to _candidate_inputs, not verified again.
        verified_snapshot = _verified_snapshot_sources(cmd)
        # One immutable submission clock covers queueing, restarts and every
        # stage; a new claim never receives a fresh provider budget.
        from app.features.plan_generation.application.dispatch_budget import (
            submission_deadline_monotonic, monotonic as generation_monotonic,
        )

        generation_deadline = submission_deadline_monotonic(cmd.generation_deadline_at)
        _GENERATION_DEADLINE_BY_JOB[job_id] = generation_deadline
        timeout_s = max(0.0, generation_deadline - generation_monotonic())
        budget_model, _budget_profile, budget_source = await db_in_thread(resolve_timeout_budget)
        if budget_model != settings.PLAN_V2_MODEL:
            logger.info(
                "plan_budget_derived_from_running_model job_id=%s running=%s configured=%s "
                "attempt_watchdog_s=%.0f source=%s",
                job_id,
                budget_model,
                settings.PLAN_V2_MODEL,
                timeout_s,
                budget_source,
            )

        _doctor_id, _patient_id = cmd.doctor_id, cmd.patient_id
        _clinic_id = cmd.clinic_id

        # BIND THE TENANT TO THIS WORKER'S SESSION.
        #
        # The worker opens bare sessions, so the `after_begin` listener took its
        # "non-request / non-tenant session -> allow-all (unset var)" branch
        # (app/db/rls_session.py) and `app.clinic_id` was not set for a single
        # query the generation pipeline issued. Inside the worker the predicate
        # written into each query was therefore the ENTIRE tenancy — no second
        # line of defence at all, while the same reads from an HTTP request had
        # two.
        #
        # This changes nothing under the permissive policy shipping today (the
        # per-clinic feature flag still decides, and an unset variable still
        # allows all). It is the difference between a worker that sees one
        # clinic and a worker that sees every clinic the day
        # RLS_FAIL_CLOSED_HARDENING is applied — and it is what gives the
        # patient-history reads in patient_repo something a row policy can
        # enforce.
        _clinic_token = set_current_clinic(cmd.clinic_id)

        try:
            llm_provider = await db_in_thread(build_llm_provider)
        except LLMUpstreamError as exc:
            # e7: no enabled provider is configured. Only an operator ends that.
            raise LLMUpstreamError(
                "No enabled configured generation provider is available.",
                code="PROVIDER_NOT_CONFIGURED",
            ) from exc
        # THE VENDOR DECISION IS ON THE JOB BEFORE THE FIRST REQUEST
        # (provider_selection.py). A substituted vendor that only a process log
        # knew about is the silent fallback the charter forbids; the job read,
        # the ledger and the review screen state it from this durable row.
        from app.features.plan_generation.infrastructure.provider_selection import (
            record_selection,
            selection_of,
        )

        vendor_selection = selection_of(llm_provider)

        def _record_vendor_selection() -> None:
            # FENCED ON THIS CLAIM, like every other side-table write: a
            # displaced claim (the job row already at its next attempt) writes
            # nothing and stops quietly at its next dispatch, exactly as before
            # this record existed (gate on eeaff404: one event row where the
            # displaced-claim test expects none).
            from app.features.plan_generation.infrastructure.job_repo import claim_is_current

            if not claim_is_current(db, job_id=job_id):
                db.rollback()
                return
            record_selection(db, job_id=job_id, attempt=_attempt_no, selection=vendor_selection)
            db.commit()

        try:
            await db_in_thread(_record_vendor_selection)
        except Exception:  # noqa: BLE001 - a record that cannot be written never stops a generation
            # The decision is still on the ledger rows (fallback_reason) and in
            # this log; the job read serves provider_selection: null for it.
            logger.error(
                "plan_job_vendor_selection_unrecorded job_id=%s configured=%s effective=%s reason=%s",
                job_id, vendor_selection.configured, vendor_selection.effective, vendor_selection.reason,
                exc_info=True,
            )
            try:
                db.rollback()
            except Exception:  # noqa: BLE001
                pass
        if vendor_selection.substituted:
            logger.warning(
                "plan_job_vendor_substituted job_id=%s configured=%s effective=%s reason=%s",
                job_id, vendor_selection.configured, vendor_selection.effective, vendor_selection.reason,
            )
        # The three-call pipeline's evidence cache is write-through (P1-T7).
        from app.features.plan_generation.infrastructure.retrieval_permissions import worker_source_use
        permission_use = await db_in_thread(lambda: _released(db, lambda: worker_source_use(
            db, job_id=job_id, patient_id=cmd.patient_id, clinic_id=cmd.clinic_id,
            worker_attempt=_attempt_no, session_factory=SessionLocal,
        )))
        evidence_retriever = build_evidence_retriever(db, write_through=True, permission_use=permission_use)

        # The three-call pipeline writes every plan (A-CALL-3); there is no other path.
        try:
            from app.features.plan_generation.application.candidate_runner import (
                run_candidate_generation,
            )
            from app.features.plan_generation.infrastructure.configured_policy import (
                generation_provider,
            )
            from app.features.plan_generation.infrastructure.candidate_checkpoint import (
                CheckpointEvidenceRetriever,
                CheckpointExerciseRepo,
                SqlCandidateCheckpoint,
            )
            from app.features.plan_generation.infrastructure.native_plan_media import (
                worker_native_media_admission,
            )

            # The bundle the dispatcher pass that started this job already
            # loaded and checked (HX F-G14); loaded here only for a job started
            # any other way.
            handed_policy = _POLICY_BY_JOB.pop(job_id, None)
            candidate_policy = handed_policy if handed_policy is not None else _candidate_policy()
            candidate_subject = {
                "patient_id": cmd.patient_id,
                "clinic_id": cmd.clinic_id,
                "doctor_id": cmd.doctor_id,
                "job_id": job_id,
            }
            checkpoint = SqlCandidateCheckpoint(
                subject=candidate_subject,
                policy_hash=candidate_policy.policy_hash(),
                worker_id=get_worker_id(),
            )
            if _attempt_no > 1:
                from app.features.plan_generation.jobs.recovery_budget import (
                    continuation_seconds_remaining,
                )
                from app.features.plan_generation.application.dispatch_budget import (
                    CandidateJobBudgetBoundary,
                    FINALIZATION_RESERVE_SECONDS,
                )

                remaining_wall = await db_in_thread(
                    lambda: _released(db, lambda: continuation_seconds_remaining(db, job_id))
                )
                if remaining_wall is not None:
                    candidate_wall_budget_limited = remaining_wall <= float(timeout_s)
                    if remaining_wall < float(timeout_s):
                        # The bounded continuation ends first: the attempt's
                        # clock, lease and watchdog all end with it.
                        generation_deadline -= float(timeout_s) - max(0.0, remaining_wall)
                        _GENERATION_DEADLINE_BY_JOB[job_id] = generation_deadline
                        timeout_s = max(0.0, generation_deadline - generation_monotonic())
                    if remaining_wall <= FINALIZATION_RESERVE_SECONDS:
                        raise CandidateJobBudgetBoundary(
                            "The generation's bounded continuation time has expired."
                        )
            # The worker lease ends with the attempt's watchdog: the deadline
            # plus the finalization tail, never a separately sized number.
            candidate_deadline = generation_deadline

            # The patient's record name, so the de-identifier can withhold it
            # wherever the case writes it (register DA-3). NO DISPATCH WITHOUT IT
            # (SILENT-5): an unreadable name used to be logged and the run went on
            # with the label and pattern passes only, so an unlabelled patient or
            # caregiver name left the server. Retried through an outage; a read
            # that still fails stops this attempt before any dispatch, and the
            # failure path below makes the job wait and resume (never failed).
            try:
                known_identifiers = await retry_db_outage(
                    lambda: db_in_thread(
                        lambda: _released(
                            db, lambda: _patient_known_identifiers(db, cmd.patient_id, cmd.clinic_id)
                        )
                    ),
                    label="patient_known_identifiers",
                )
            except Exception:
                logger.error("patient_identity_unreadable job_id=%s - nothing dispatched", job_id)
                raise

            inputs = _candidate_inputs(cmd, verified_snapshot)
            # THE JOB'S HOLD, FROM ITS DURABLE WAITS. A bound this attempt meets
            # behind that hold is reported as the hold (doctor_draft.held_cause),
            # not as the processing limit it spent. Unreadable: no hold is
            # claimed, and the draft names the bound itself.
            try:
                from app.features.plan_generation.jobs.ai_service_wait import latest_hold

                held_for = await db_in_thread(lambda: _released(db, lambda: latest_hold(db, job_id)))
            except Exception:  # noqa: BLE001 - attribution never stops a generation
                logger.warning("plan_job_hold_unreadable job_id=%s", job_id, exc_info=True)
                held_for = None
            outcome = await asyncio.wait_for(
                run_candidate_generation(
                    llm=llm_provider,
                    # The vendor the leaf dispatches to (PLAN_LLM_PROVIDER): the
                    # pipeline's privacy gate grades the dispatch to THIS vendor.
                    provider_name=getattr(llm_provider, "_configured_provider_name", None) or generation_provider(),
                    evidence_retriever=CheckpointEvidenceRetriever(
                        evidence_retriever,
                        checkpoint,
                        job_deadline_monotonic=candidate_deadline,
                    ),
                    exercise_repo=CheckpointExerciseRepo(
                        SqlExerciseRepo(db, permission_use=permission_use),
                        checkpoint,
                        job_deadline_monotonic=candidate_deadline,
                    ),
                    policy=candidate_policy,
                    case_text=inputs.case_text,
                    target_language=cmd.output_language.value,
                    generation_strategy=cmd.generation_strategy,
                    presentation_contract_version=cmd.presentation_contract_version,
                    source_ids=inputs.source_ids,
                    source_texts=inputs.source_texts,
                    subject=candidate_subject,
                    checkpoint=checkpoint,
                    report_progress=report,
                    job_deadline_monotonic=candidate_deadline,
                    generation_deadline_monotonic=generation_deadline,
                    accepted_withheld_label_lines=tuple(cmd.withhold_ambiguous_label_lines),
                    released_label_lines=tuple(cmd.release_ambiguous_label_lines),
                    known_identifiers=known_identifiers,
                    # d34 + d31: every attachment the plan was prepared
                    # without; the plan names them as Doctor Attention
                    # (CLINICAL_DOCUMENT_NOT_ATTACHED).
                    documents_not_attached=inputs.documents_not_attached,
                    # The final binding admits reviewed registry demonstrations
                    # only as managed native objects, under this worker's own
                    # claim and current source rights (P3 native gateway root).
                    media_admission=worker_native_media_admission(permission_use),
                    held_for=held_for,
                    # LANG-1: no language requested or recorded: the case's own decides.
                    language_from_case=cmd.output_language_source == "case",
                ),
                # What remains of the attempt plus the tail, read as the run
                # starts: the identity read above spent the clock.
                timeout=max(0.0, generation_deadline - generation_monotonic()),
            )
        finally:
            # THE BEAT COVERS THE PAID WORK, AND ONLY THE PAID WORK.
            #
            # Everything past this point is bookkeeping: the ledger write, the
            # terminal state write, the doctor's notifications. Beating through
            # them would make "the row is no longer ours" ambiguous — our OWN
            # terminal write makes it true — and the beat now abandons the run
            # when it sees that, which would kill the notifications the doctor
            # depends on. Stopping here makes the signal mean exactly one thing:
            # displacement. The lease itself is kept through the bookkeeping by
            # a separate beat that never cancels (abandon_on_loss=False): the
            # bookkeeping can outlast HEARTBEAT_STALE_SECONDS (an outage waited
            # out for a minute per write), and a finished job whose beat had
            # stopped was re-queued and generated again (OM-9).
            if heartbeat is not None:
                heartbeat.cancel()
                heartbeat = None

        # The lease still has to cover the bookkeeping below; this beat keeps
        # it without ever cancelling the run (see _heartbeat_loop, OM-9).
        heartbeat = asyncio.create_task(
            _heartbeat_loop(job_id, None, abandon_on_loss=False)
        )
        # A technical-stop draft enters review WITHOUT certifying the stage it
        # stopped in: that stage is recorded `stopped`, never `done`
        # (clinical_stages.advance_clinical_stage; staging 05d9d0e9 9107-9109).
        _draft = (getattr(outcome, "safety_meta", None) or {}).get("doctor_draft") or {}
        from app.features.plan_generation.application.doctor_draft import draft_outcome
        from app.features.plan_generation.application.generation_outcome import STOPPED_TECHNICAL

        # The producer's own constant, never a literal: 79d4fcee renamed the
        # outcome to `stopped_technical` and this comparison kept the old
        # `technical_stop`, so every stopped stage was written `done`.
        _draft_outcome = draft_outcome(str(_draft["cause"])) if _draft.get("cause") else None
        await report("prepare_review", preceding_stopped=_draft_outcome == STOPPED_TECHNICAL)

        # Both generation implementations cross the same identity boundary.
        # The candidate deliberately leaves identity fields empty; model text
        # must never decide which Patient is named in the ledger or plan UI.
        from app.features.plan_generation.infrastructure.patient_identity import (
            bind_plan_patient_identity,
        )

        # The command the evidence ledger is written for: the job's, unless
        # the patient is gone (d30), when the plan is kept unlinked.
        ledger_cmd = cmd
        try:
            await db_in_thread(
                lambda: bind_plan_patient_identity(
                    db, outcome.plan, patient_id=cmd.patient_id, clinic_id=cmd.clinic_id
                )
            )
        except PatientNotFound:
            # NEVER-FAIL d30: THE PLAN WAS PAID FOR; THE PATIENT LEFT. The
            # record is no longer in this clinic (removed or transferred) after
            # the three calls were bought. Failing the job discarded paid work;
            # it is kept, linked to no patient, with Doctor Attention, and no
            # ledger row names a patient it cannot reach.
            logger.warning("plan_v2_job_patient_unavailable_plan_kept job_id=%s", job_id)
            outcome = _kept_unlinked(outcome, cmd.output_language.value)
            ledger_cmd = cmd.model_copy(update={"patient_id": None})

        # Mandatory evidence-ledger gate: a patient-linked plan MUST have its
        # signed, append-only audit row, and the row exists only for a success
        # that committed. It is built and signed here and inserted by
        # mark_succeeded in the job's own fenced success transaction: a success
        # that does not commit (deadline overrun, displaced claim, process loss,
        # outage) leaves no row, and the attempt that does commit writes the one
        # row its result names. It used to commit on its own first, so each of
        # those left a signed "plan generated, review required" row of a plan no
        # job holds - in the doctor's pending reviews for good - and a recovered
        # attempt signed a second. A row that cannot be built or inserted fails
        # closed (LedgerWriteError -> DomainError handler); case-history-only runs
        # (patient_id is None) legitimately have none and are NOT gated.
        # The result the doctor is offered, built once: the ledger signs its plan
        # body (C7-4) and the job stores it, naming the ledger row below.
        review = await db_in_thread(lambda: _outcome_to_result(outcome, cmd=cmd))
        try:
            ledger_entry = build_ledger_entry(cmd=ledger_cmd, outcome=outcome, review=review)
        except Exception as exc:
            logger.exception("evidence_ledger_write_failed job_id=%s", job_id)
            if ledger_cmd.patient_id is not None:
                raise LedgerWriteError(
                    f"Evidence ledger could not be written for job {job_id}"
                ) from exc
            ledger_entry = None
        if ledger_cmd.patient_id is not None and ledger_entry is None:
            # Defensive: a patient-linked plan must never succeed without a
            # ledger row. build_ledger_entry only returns None for the
            # patient-less flow, so this is an invariant breach, not a skip.
            raise LedgerWriteError(
                f"Evidence ledger returned no id for patient-linked job {job_id}"
            )

        review["__meta"]["evidence_ledger_id"] = (
            str(ledger_entry.plan_id) if ledger_entry is not None else None
        )
        _persisted = await job_repo.mark_succeeded(
            job_id=job_id, result=review, evidence_ledger=ledger_entry
        )
        if not _persisted:
            # LOST THE FENCE: the row is no longer this worker's running job
            # (cancelled, requeued, or re-claimed elsewhere). Nothing was
            # written, so nothing downstream may act as though it was — no
            # success usage row and, above all, no "plan awaiting approval"
            # notification, whose 24-hour dedup key would then suppress the
            # notification of the worker that really does persist the plan
            # (audit H2). The loser returns silently; the winner reports.
            logger.warning(
                "plan_v2_job_success_discarded_fenced_out job_id=%s worker_id=%s",
                job_id,
                get_worker_id(),
            )
            return
        from app.features.plan_generation.application.generation_outcome import terminal_outcome

        logger.info(
            "plan_v2_job_done job_id=%s outcome=%s in=%d out=%d cost=%.4f ledger=%s",
            job_id,
            # The typed outcome, not the status: a saved technical-stop draft is
            # `succeeded` but never a completed generation.
            terminal_outcome(review),
            outcome.llm_input_tokens,
            outcome.llm_output_tokens,
            outcome.estimated_cost_usd,
            review["__meta"]["evidence_ledger_id"] or "skipped",
        )

        _succeeded = True

        # Completion notices are already durable in the same fenced commit, and
        # mark_succeeded sent their prepared pushes right after it (E2-7); a
        # push it could not send stays queued for the host's retry sweeper.

    # ORDER MATTERS. The claim's refusal first, by name: a BaseException the
    # handlers below must never see. Then the typed errors, before the
    # watchdog's TimeoutError: LLMTimeoutError is a TimeoutError too, and
    # caught there every per-call deadline was recorded as JOB_TIMEOUT.
    except ClaimNotCurrentError as e:
        # The job is no longer this claim's running job: another claim took it,
        # it was requeued, or the doctor cancelled it. That is not a failure, and
        # every terminal write is fenced and would match nothing, so none is
        # attempted. The finally still runs its claim-gated bookkeeping.
        logger.info(
            "plan_job_claim_displaced_stop job_id=%s attempt=%s reason=%s", job_id, _attempt_no, e
        )
    except ClinicalContextNeedsInput as e:
        logger.info("plan_v2_job_needs_clinician_input job_id=%s", job_id)
        # A clinical pause is a terminal state too, and it says what happened to
        # the run on the ROW, not only in a log line. It carried no self-report
        # at all on any of the 30 such jobs, and reading one back through the
        # API on 2026-09-07 (job 861d026e) still returned nothing: the ending
        # most in need of explanation was the only one that could not describe
        # itself.
        _held_report = partial_self_report("", "clinical_context_review")
        logger.info(
            "plan_v2_job_self_report job_id=%s state=needs_clinician_input report=%s",
            job_id,
            _held_report,
        )
        await job_repo.mark_needs_clinician_input(
            job_id=job_id, assessment=e.assessment, self_report=_held_report
        )
    except DomainError as e:
        if e.code == "CANDIDATE_JOB_BUDGET_BOUNDARY":
            if heartbeat is not None:
                heartbeat.cancel()
                await asyncio.gather(heartbeat, return_exceptions=True)
                heartbeat = None
            if not candidate_wall_budget_limited and await job_repo.requeue_at_budget_boundary(
                job_id=job_id
            ):
                logger.info(
                    "plan_job_continues_from_checkpoint job_id=%s attempt=%s", job_id, _attempt_no
                )
                _DISPATCH_WAKE.set()
                return
            # The bounded continuations are spent (c16): the job waits for a
            # fresh attempt instead of failing, adopting every completed call.
            if await wait_instead_of_failing("CANDIDATE_JOB_BUDGET_EXHAUSTED", e):
                return
            # Ownership was lost. mark_failed keeps its own owner fence; never
            # buy a fresh job.
            _exhausted_msg = (
                "Generation reached its bounded worker recovery limit. Completed "
                "stages are retained for operator review."
            )
            _recorded = await job_repo.mark_failed(
                job_id=job_id,
                code="CANDIDATE_JOB_BUDGET_EXHAUSTED",
                message=_exhausted_msg,
                detail="No next provider call was dispatched at the worker budget boundary.",
            )
            # Every other terminal failure writes its ai_audit_logs row; this
            # one wrote none (ledger OM-10).
            if _recorded is not False:
                _record_terminal_failure(job_id=job_id, code="CANDIDATE_JOB_BUDGET_EXHAUSTED")
                await audit_failure(
                    db,
                    payload=payload,
                    job_id=job_id,
                    code="CANDIDATE_JOB_BUDGET_EXHAUSTED",
                    message=_exhausted_msg,
                )
            return
        logger.warning("plan_v2_job_domain_error job_id=%s code=%s", job_id, e.code)
        _code, _msg = e.code, e.message
        if _code in {
            "LLM_UPSTREAM_ERROR",
            "LLM_POSTPROCESSING_ERROR",
            "LLM_RUNTIME_DEPENDENCY_MISSING",
            "LLM_DEGENERATE_OUTPUT",
        }:
            from app.features.plan_generation.application.technical_failure import (
                technical_failure_summary,
            )

            _msg = technical_failure_summary(e)["message"]
        # v1.1 §13 — RUNTIME-PROVEN GAP (job f0cb3913, 2026-09-01): chain
        # exhaustion reaches this branch WRAPPED as LLMUpstreamError, so the
        # provider-shaped reclassification in the generic handler never fired
        # and every provider death still read LLM_UPSTREAM_ERROR. Walk the
        # CAUSE CHAIN for the original provider exception and classify from
        # there; the wrapped code survives only when no provider-shaped cause
        # exists.
        if _code == "LLM_UPSTREAM_ERROR":
            _pc, _pm = _classify_provider_cause(e)
            if _pc:
                _code, _msg = _pc, _pm
        if await wait_instead_of_failing(_code, e):
            return
        # e5, e6, e7, e12: the operator's to repair; waiting, never failed.
        if await hold_for_operator(_code, e):
            return
        _record_terminal_failure(job_id=job_id, code=_code, exc=e)
        _recorded = await job_repo.mark_failed(
            job_id=job_id,
            code=_code,
            message=_msg,
            detail=_cause_chain(e),
            failure_trace={
                **(_forensic_trace(e) or {}),
                "raw_error_chain": _encrypted_cause_chain(e),
                "self_report": partial_self_report(_code, "domain_error"),
            },
        )
        if _recorded is not False:
            await audit_failure(db, payload=payload, job_id=job_id, code=_code, message=_msg)
    except asyncio.TimeoutError:
        logger.error("plan_v2_job_timeout job_id=%s", job_id)
        # c5: the attempt watchdog fired; the job waits and resumes (D-1).
        if await wait_instead_of_failing("JOB_TIMEOUT", sys.exc_info()[1]):
            return
        # Pass the TimeoutError itself. Passing None returned before the span
        # block, so a timed-out generation produced an ERROR trace and NOTHING
        # in the `exceptions` table -- which is the alert surface this was added
        # to fill, and a watchdog timeout is exactly the failure an operator
        # most needs paged about.
        _record_terminal_failure(job_id=job_id, code="JOB_TIMEOUT", exc=sys.exc_info()[1])
        _fail_code = "JOB_TIMEOUT"
        _fail_msg = f"Generation exceeded {timeout_s:.0f}s."
        _recorded = await job_repo.mark_failed(
            job_id=job_id,
            code=_fail_code,
            message=_fail_msg,
            detail=f"attempt watchdog fired at {timeout_s:.0f}s (attempt deadline + finalization tail)",
            # The run states its own condition even here. A JOB_TIMEOUT is
            # precisely the failure `_self_check` was meant to catch and never
            # could, because it only ran on the success path.
            failure_trace={
                **(_forensic_trace(sys.exc_info()[1]) or {}),
                "raw_error_chain": _encrypted_cause_chain(sys.exc_info()[1]),
                "self_report": partial_self_report(_fail_code, "timeout"),
            },
        )
        if _recorded is not False:
            await audit_failure(
                db, payload=payload, job_id=job_id, code=_fail_code, message=_fail_msg
            )
    except asyncio.CancelledError:
        # Deliberately NOT marked failed, whoever cancelled. On a shutdown drain
        # the row is released back to the queue by release_jobs_for_shutdown and
        # the next process resumes it; on a doctor's cancel the row is already
        # cancelled; on a lost claim it belongs to its new owner. Marking it
        # failed here would destroy a generation someone else still holds.
        #
        # The log names WHICH of them it was. It said "for_shutdown" for every
        # cancel, so a doctor's cancel and a displaced claim read as deploys
        # (ledger C6-7).
        logger.warning(
            "plan_v2_job_cancelled job_id=%s reason=%s",
            job_id,
            _CANCEL_REASON.pop(job_id, "unattributed"),
        )
        raise
    except Exception:  # noqa: BLE001
        logger.error(
            "plan_v2_job_unexpected_error job_id=%s causes=%s",
            job_id,
            _cause_chain(sys.exc_info()[1]),
        )
        _fail_code = "UNEXPECTED_ERROR"
        _fail_msg = f"Unexpected error during plan generation. job_id={job_id}"
        from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError
        if isinstance(sys.exc_info()[1], PermissionAuthorityError):
            _fail_code = "SOURCE_PERMISSION_REQUIRED"
            _fail_msg = "Source access or reuse authority requires operator review."
        # A raw provider exception can reach this boundary from any stage whose
        # call bypassed a Fallback wrapper (live job c0d0fb5b: the complexity
        # profiler surfaced Anthropic's credit-balance 400 untyped). Classify
        # once here so provider health/account/quota failures always carry the
        # stable upstream code instead of UNEXPECTED_ERROR.
        try:
            from app.services.llm_error_classifier import (
                ProviderFailureKind,
                classify_provider_failure,
            )

            _exc = sys.exc_info()[1]
            # Only exceptions that are structurally provider-shaped may be
            # reclassified: SDK/http errors carry a status_code (or come from a
            # provider/transport module). An application ValueError whose text
            # merely mentions "timeout" must stay UNEXPECTED_ERROR — the
            # classifier's text heuristics are meaningful only at the provider
            # boundary.
            _mod = type(_exc).__module__ or ""
            _provider_shaped = getattr(_exc, "status_code", None) is not None or _mod.startswith(
                ("openai", "anthropic", "google", "httpx", "httpcore")
            )
            # A database that stayed unreachable past the outage retry, outside
            # a provider call (a terminal write after a finished plan, above
            # all). It judged nothing about the case, so it is transient and a
            # retry resumes; UNEXPECTED_ERROR was not retryable, and the doctor
            # paid for all three layers again (review Important 3). Never for a
            # provider's error: is_db_outage walks __context__, and a refusal
            # raised while an outage was handled is still the provider's.
            if not _provider_shaped and _db_unreachable(_exc):
                from app.features.plan_generation.application.technical_failure import (
                    MESSAGES,
                )

                _fail_code = "DATABASE_UNAVAILABLE"
                _fail_msg = MESSAGES[_fail_code]
            if _provider_shaped:
                _disp = classify_provider_failure(_exc)
                # v1.1 §13: do NOT collapse distinguishable provider failures
                # into one generic class. The classifier already knows the kind;
                # carry it into the durable error_code so 15 quota deaths stop
                # reading identically to 15 timeouts (live: every RU failure of
                # 2026-09-01 surfaced as LLM_UPSTREAM_ERROR while the causes
                # were sol-timeout + anthropic-credit-400 + gemini-quota-429).
                _status = getattr(_disp, "status", None)
                if _disp.kind is ProviderFailureKind.ACCOUNT_UNAVAILABLE:
                    from app.services.llm_error_classifier import account_cannot_pay

                    _fail_code = (
                        "PROVIDER_QUOTA_EXHAUSTED" if account_cannot_pay(_exc, structured_only=True)
                        else "PROVIDER_AUTH_FAILURE"
                    )
                    _fail_msg = (
                        "A generation provider account is unavailable "
                        "(credit/quota/authentication). Check provider billing."
                    )
                elif _disp.kind is ProviderFailureKind.TRANSIENT_UNAVAILABLE:
                    if _status == 429:
                        _fail_code = "PROVIDER_RATE_LIMIT"
                        _fail_msg = (
                            "Generation providers are rate-limited or out of "
                            "quota; the request may be retried later."
                        )
                    elif isinstance(_status, int) and 500 <= _status < 600:
                        _fail_code = "PROVIDER_5XX"
                        _fail_msg = (
                            "A generation provider returned a server error; "
                            "the request may be retried."
                        )
                    else:
                        _fail_code = "PROVIDER_TIMEOUT"
                        _fail_msg = "Generation providers timed out; the request may be retried."
                elif _disp.kind is ProviderFailureKind.CAPABILITY_UNAVAILABLE:
                    _fail_code = "PROVIDER_REQUEST_INVALID"
                    _fail_msg = "No configured provider supports this request shape."
        except Exception:  # noqa: BLE001 — classification must never mask the failure
            pass
        # `sys.exc_info()[1]` rather than a bound name: this handler is
        # `except Exception:` with no `as`, and `_exc` above is bound inside a
        # nested try that can exit early. A NameError here would turn a handled
        # failure into an unhandled one, in the one place that must never happen.
        # c2, c8: a provider or database outside a layer waits and resumes.
        if await wait_instead_of_failing(_fail_code, sys.exc_info()[1]):
            return
        # d28, e5, e6: an unexpected error or a provider's configuration
        # refusal waits with an operator alert; it is never the doctor's failure.
        if await hold_for_operator(_fail_code, sys.exc_info()[1]):
            return
        _record_terminal_failure(job_id=job_id, code=_fail_code, exc=sys.exc_info()[1])
        _recorded = await job_repo.mark_failed(
            job_id=job_id,
            code=_fail_code,
            message=_fail_msg,
            detail=_cause_chain(sys.exc_info()[1]),
            failure_trace={
                **(_forensic_trace(sys.exc_info()[1]) or {}),
                "raw_error_chain": _encrypted_cause_chain(sys.exc_info()[1]),
                "self_report": partial_self_report(_fail_code, "unexpected_error"),
            },
        )
        if _recorded is not False:
            await audit_failure(
                db, payload=payload, job_id=job_id, code=_fail_code, message=_fail_msg
            )
    finally:
        _GENERATION_DEADLINE_BY_JOB.pop(job_id, None)
        _CANCEL_REASON.pop(job_id, None)
        # One persistence boundary for every terminal path. Resolve HERE, in the
        # task that owns the ContextVar; executor threads do not inherit it.
        try:
            _totals = spend_ledger.totals()
            if _succeeded:
                await db_in_thread(
                    lambda: _record_generation_usage(
                        db,
                        _doctor_id,
                        _patient_id,
                        _clinic_id,
                        _totals,
                        success=True,
                    )
                )
            else:
                await db_in_thread(
                    lambda: _record_failed_usage(db, _doctor_id, _patient_id, _clinic_id, _totals)
                )
            # The job row is the API's generation-level summary. Persist the
            # same ledger aggregate on every terminal path so it cannot disagree
            # with canonical per-call usage rows when the pipeline abstains.
            await job_repo.record_usage(job_id=job_id, totals=_totals)

            # THE GENERATION STATES ITS OWN CONDITION.
            #
            # Every contract violation this system has shipped was found by a
            # human reading a stack trace: the 3-logical-call contract was
            # broken by 11 physical calls for months and nothing said so. A
            # green suite could not catch it, because the violation lives in the
            # correlation between the job row, the usage ledger, the event
            # ledger and the plan row, and nothing ever put those side by side.
            #
            # So every terminal generation now computes its own condition from
            # durable state and SAYS what it broke. `violations` is non-empty
            # exactly when something that must never happen has happened, and it
            # is emitted at ERROR so an operator alert can fire on it -- the same
            # reasoning as _record_terminal_failure above.
            #
            # Best-effort by construction: observability must never be able to
            # turn a handled outcome into an unhandled one.
            #
            # Only an attempt this process CLAIMED states it. The loser of a
            # claim race (two gunicorn workers poll one queue) used to compute
            # the record mid-flight of the winner's attempt and log it as its
            # own -- staging 05d9d0e9's `multiple_workers` ERROR came from the
            # loser, 15 ms after it logged `plan_job_claim_lost`.
            if _claimed_this_attempt:
                try:
                    from app.features.plan_generation.application import (
                        generation_condition as _condition_record,
                    )

                    _condition = await db_in_thread(
                        lambda: _condition_record.generation_condition(db, job_id)
                    )
                    _log_generation_condition(job_id, _condition)
                except Exception:  # noqa: BLE001
                    logger.warning("generation_condition_unavailable job_id=%s", job_id)
            reconciliation = await db_in_thread(
                lambda: _canonical_usage_if_claim_current(db, job_id=job_id)
            )
            if reconciliation["legacy_ambiguous_calls"]:
                logger.warning(
                    "plan_usage_legacy_linkage_unknown job_id=%s calls=%s",
                    job_id,
                    reconciliation["legacy_ambiguous_calls"],
                )
            # THE POST-JOB WATCHDOG (owner directive 2026-10-16 §3), LAST: after the
            # terminal write and after every usage row and the canonical ledger
            # reconciliation above are on disk, grade the persisted records and
            # write the one durable watchdog_audit event. Event-driven, in the task
            # that wrote the state; the sweep reconciles a missed one. Best effort
            # by construction: it reports, it never changes the outcome, and its
            # latency delays no bookkeeping (A-DUR-10 reads the owner's rows right
            # after the status turns terminal).
            if _claimed_this_attempt:
                try:
                    from app.features.plan_generation.infrastructure.watchdog_audit import audit_job

                    # Fenced on the claim: a displaced worker audits nothing.
                    _watchdog = await db_in_thread(lambda: audit_job(db, job_id, require_claim=True))
                    if _watchdog is None:
                        logger.info("plan_v2_watchdog_skipped job_id=%s reason=not_terminal_or_fenced", job_id)
                except Exception:  # noqa: BLE001
                    logger.error("plan_v2_watchdog_failed job_id=%s causes=%s", job_id, _cause_chain(sys.exc_info()[1]))
        except Exception:
            logger.error(
                "plan_v2_usage_record_failed job_id=%s causes=%s",
                job_id,
                _cause_chain(sys.exc_info()[1]),
            )
        if heartbeat is not None:
            heartbeat.cancel()
        await _close_off_loop(db)
        # Released AFTER the session is closed: every write above -- the usage
        # rows, the terminal state, the ledger aggregate -- is this tenant's and
        # must be made under this tenant's context.
        if _clinic_token is not None:
            reset_current_clinic(_clinic_token)


from app.services.generation_notifications import _escalation_push_text as _escalation_push_text


def _language_self_report(
    cmd: GeneratePlanCommand,
    public: dict[str, Any],
    *,
    verdicts: Any = None,
    withheld: Any = (),
    presentation: Any = None,
) -> dict[str, Any]:
    """What the job asked for, what it resolved, and what it ACTUALLY produced.

    Why this exists
    ---------------
    Every Uzbek-Cyrillic defect found so far was found by reading code, because
    nothing in the request path ever declared its own language decision. A value
    could be resolved correctly at the API boundary and then truncated, folded, or
    rejected three layers downstream, and the response looked identical either
    way — there was no observable to assert on, so tests could not catch it and
    only inspection could.

    This block makes the request state its own condition. `consistent` is a
    single boolean an automated check can assert on every call, without knowing
    where in the pipeline a drop might occur:

      requested -> (source) -> resolved -> stamped -> observed script

    A break anywhere in that chain flips it to False. `mismatches` names which
    link broke so a failure is diagnosable from the response alone.

    NOT a validation gate: this is an observation. It never blocks or alters a
    plan — a plan reaching the doctor is invariant #1. It only reports.
    """
    resolved = cmd.output_language
    stamped = str(public.get("output_language") or "")
    # AN ENGLISH-MASTER RUN IS CHECKED AS ONE (root L2). Its body is the English
    # master (candidate_pipeline forces "en"; plan_presentations.MASTER_CONTRACT)
    # and the requested language is one of four presentations derived from it.
    # This report compared that English master with the REQUESTED language, so
    # every non-English generation was `language_inconsistent` (staging 3/3:
    # stamped='en' != resolved='uz', every field "wrong script") and was
    # escalated plan_self_check_failed + SELF_CHECK_UNREVIEWED whatever its
    # translations were. The master is checked against English; every READY
    # presentation against its own language. A presentation that is not READY is
    # never served (approval's PRESENTATION_NOT_READY owns it), so its state is
    # observed here, not judged.
    from app.features.plan_generation.application.plan_presentations import (
        LANGUAGES as PRESENTATION_LANGUAGES,
        MASTER_CONTRACT,
        materialize_presentation,
    )

    master = presentation[0] if isinstance(presentation, (tuple, list)) and len(presentation) == 2 else None
    views = presentation[1] if master is not None else None
    master_mode = isinstance(master, dict) and master.get("contract_version") == MASTER_CONTRACT
    body_language = PlanLanguage.EN if master_mode else resolved
    mismatches = []
    # STAGING 2026-10-16 (job 54185d9d, cf20b230): the body the worker persists is
    # the DISPLAYED presentation, projected and stamped by
    # candidate_runner.presented_plan_body - "ru" with a Russian body - not the
    # English master. Judging that body as the master reported every non-English
    # job "stamped='ru' != master='en'" + every field wrong-script. In master
    # mode the English master's own plan is what is checked against English, and
    # the stamp must name the language the body was projected into.
    if master_mode:
        displayed = str((views or {}).get("displayed_language") or "") if isinstance(views, dict) else ""
        master_plan = master.get("plan") if isinstance(master.get("plan"), dict) else None
        if master_plan is not None:
            public = master_plan
        # A master-mode body is stamped either with the language it was projected
        # into (the persisted shape) or "en" (the master itself); anything else
        # mis-keys every downstream localisation table.
        if stamped not in {displayed, PlanLanguage.EN.value} - {""}:
            mismatches.append(f"stamped={stamped!r} not in {{displayed={displayed!r}, 'en'}}")
    # The language the plan is STAMPED with must be the one its body is written
    # in, or every downstream exact-key localisation table silently misses.
    elif stamped != body_language.value:
        mismatches.append(
            f"stamped={stamped!r} != resolved={body_language.value!r}")
    # An explicit request must be honoured verbatim once canonicalised.
    if cmd.output_language_requested is not None:
        canonical = PlanLanguage.from_str(cmd.output_language_requested)
        if canonical is not resolved:
            mismatches.append(
                f"requested={cmd.output_language_requested!r} "
                f"resolved to {resolved.value!r}, expected {canonical.value!r}"
            )
    checked = _body_language_checks(public, body_language, verdicts=verdicts, withheld=withheld)
    mismatches.extend(checked["mismatches"])
    presentations: dict[str, str] = {}
    if master_mode:
        rows = (views or {}).get("presentations") if isinstance(views, dict) else None
        for language in PRESENTATION_LANGUAGES[1:]:
            row = (rows or {}).get(language) if isinstance(rows, dict) else None
            try:
                if not isinstance(views, dict) or views.get("master_revision") != master.get("revision"):
                    raise ValueError("stale presentation set")
                body = materialize_presentation(master, row or {}, expected_language=language)
            except (ValueError, KeyError, TypeError, IndexError):
                state = (row or {}).get("state") if isinstance(row, dict) else None
                presentations[language] = str(state or "MISSING") if state != "READY" else "INVALID"
                continue
            # An empty draft materialises without error; it is not a READY presentation
            # (staging 2026-10-17: READY ×3 on four jobs whose locale_states were MISSING;
            # Fable F-10). Two readers must agree.
            if not (isinstance(body, dict) and body.get("phases")):
                presentations[language] = "MISSING"
                continue
            presentations[language] = "READY"
            own = _body_language_checks(body, PlanLanguage(language))
            mismatches.extend(f"{language}: {item}" for item in own["mismatches"])
    # LANG-1: an automatic request's language is decided from the case after ASSESS;
    # the views record that decision and its source ("case" / "case_undetermined").
    decided = views.get("requested_language_source") if master_mode and isinstance(views, dict) else None
    return {
        "requested": cmd.output_language_requested,
        "source": decided or cmd.output_language_source,
        "resolved": str(views.get("requested_language")) if decided else resolved.value,
        "stamped": stamped,
        # The language the checked body is written in: "en" for an English master.
        "body_language": body_language.value,
        "expected_script": checked["expected_script"],
        "observed_script": checked["observed_script"],
        # Named separately from the mismatch strings so a caller can act on the
        # words themselves without parsing prose.
        "foreign_prose_words": checked["foreign_prose_words"],
        # Words containing BOTH scripts: corrupted, not untranslated.
        "mixed_script_words": checked["mixed_script_words"],
        "field_script_mismatches": checked["field_script_mismatches"],
        "field_language_mismatches": checked["field_language_mismatches"],
        # Each presentation's state; a READY one was checked in its own language.
        **({"presentations": presentations} if master_mode else {}),
        "consistent": not mismatches,
        "mismatches": mismatches,
    }


def _artifact_presentation(artifact: Any) -> tuple[dict, dict] | None:
    """(English master, its presentations) of a signed artifact, or None (legacy body)."""
    from app.features.plan_generation.application.presentation_authority import active_contract

    if not isinstance(artifact, dict) or not isinstance(artifact.get("clinical_master"), dict):
        return None
    return active_contract({"__meta": {"artifact": artifact}})


def _body_language_checks(
    public: dict[str, Any],
    resolved: PlanLanguage,
    *,
    verdicts: Any = None,
    withheld: Any = (),
) -> dict[str, Any]:
    """The script and prose-word checks of one plan body against the language it is written in."""
    # Use the same typed prose boundary as the script gate. Retained signed
    # claim_text can contain serialized objects; their JSON keys and server
    # findings are provenance/diagnostics, not authored clinical prose. Joining
    # unrelated fields also made an English diagnostic share a Cyrillic sentence
    # fragment (actual staging job 415bf710). Keep field boundaries for word checks.
    prose_fields = walk_prose_fields(public)
    # The generation gate exempts `time` and `actions` as machine fields, but
    # MedicationScheduleEntry.time and Actions.*_button are localized strings.
    # Observe these schema-defined labels without changing that clinical gate.
    # Numeric clock strings have unknown script; non-string control flags are
    # deliberately not prose. Exact dose_times remain excluded by the walker.
    label_fields: list[tuple[str, str]] = []
    medications = public.get("medication_schedule")
    if isinstance(medications, list):
        for index, medication in enumerate(medications):
            value = medication.get("time") if isinstance(medication, dict) else None
            if isinstance(value, str) and value.strip():
                if re.fullmatch(r"(?:[01]?\d|2[0-3]):[0-5]\d(?:\s*[AP]M)?", value.strip(), re.I):
                    continue
                label_fields.append((f"medication_schedule.{index}.time", value))
    actions = public.get("actions")
    if isinstance(actions, dict):
        for key in ("approve_button", "edit_button", "reject_button"):
            value = actions.get(key)
            if isinstance(value, str) and value.strip():
                label_fields.append((f"actions.{key}", value))
    prose_fields.extend(label_fields)
    prose = "\n".join(text for _, text in prose_fields)
    observed = observed_script(prose)
    expected = expected_script(resolved)

    mismatches = []
    # 'unknown' means no cased letters to judge (empty/abstained plan) — absence
    # of evidence, not a wrong script, so it is not a mismatch.
    if observed != "unknown" and observed != expected:
        mismatches.append(f"script observed={observed} expected={expected}")
    # The dominant-script test above tolerates 20% Latin so that BNP, NYHA and
    # drug brands do not fail a legitimate plan. A stray English PROSE word
    # survives that tolerance: measured on a real production plan,
    # "reassessment" sat inside a Russian phase duration while this block
    # reported consistent=True. Prose words are a different measurement, so they
    # are made here rather than by loosening the script test.
    # The names the author declared it was REQUIRED to keep in their published
    # form. Without this the check reported a correct Uzbek-Cyrillic plan as
    # language_inconsistent over "6-minute walk test" (job 05d87aca,
    # 2026-09-07); a declaration is honoured only where the term actually
    # appears in the plan, so it cannot silence a leak.
    declared = public.get("untranslated_terms")
    foreign = list(dict.fromkeys(
        word
        for _, text in prose_fields
        for word in foreign_prose_words(
            text, resolved, declared if isinstance(declared, list) else None
        )
    ))
    if foreign:
        mismatches.append("foreign prose words: " + ", ".join(foreign[:8]))
    # A BROKEN WORD IS NOT A FOREIGN ONE, and calling it foreign sends the
    # reader after a translation problem that does not exist: production job
    # 57d5ffa5 reported "амaliy" — Cyrillic ам joined to Latin aliy — as a
    # foreign prose word. The unambiguous ones are folded in the pipeline's
    # kernel; what reaches here needed transliteration, which the server does
    # not do, so it is named for what it is.
    broken = list(dict.fromkeys(
        word for _, text in prose_fields for word in mixed_script_words(text)
    ))
    if broken:
        mismatches.append("mixed-script words: " + ", ".join(broken[:8]))
    field_script_mismatches = script_mismatch_paths(public, resolved)
    # A fully English label has no Cyrillic fragment for foreign_prose_words.
    # Check its script through a neutral key, then report its actual field path.
    field_script_mismatches.extend(
        path for path, value in label_fields
        if script_mismatch_paths({"localized_label": value}, resolved)
    )
    if field_script_mismatches:
        mismatches.append("wrong-script fields: " + ", ".join(field_script_mismatches[:8]))
    # WHICH LANGUAGE A FIELD IS IN IS THE VERIFIER'S VERDICT (audit X1-X3).
    # A word list and a letter list used to judge it here
    # (language_check.language_mismatch_paths). The LLM's own judgement is
    # Call 3's LANGUAGE_MEANING_ERROR per claim; the pipeline repairs or
    # withholds that claim, so a delivered claim still carrying the verdict is
    # a fault this report names. Withheld claims never reached the plan.
    gone = {str(path) for path in withheld or () if str(path or "")}

    def delivered(path: str) -> bool:
        # A withheld ancestor (an exercise, a section) takes its leaves with it.
        return not any(path == item or path.startswith(item + ".") for item in gone)

    field_language_mismatches = list(
        dict.fromkeys(
            str(row.get("claim_path") or "")
            for row in verdicts or ()
            if isinstance(row, dict)
            and str(row.get("verdict") or "") == "LANGUAGE_MEANING_ERROR"
            and str(row.get("claim_path") or "")
            and delivered(str(row.get("claim_path")))
        )
    )
    if field_language_mismatches:
        mismatches.append("wrong-language fields: " + ", ".join(field_language_mismatches[:8]))

    return {
        "expected_script": expected,
        "observed_script": observed,
        "foreign_prose_words": foreign,
        "mixed_script_words": broken,
        "field_script_mismatches": field_script_mismatches,
        "field_language_mismatches": field_language_mismatches,
        "mismatches": mismatches,
    }


def resolve_timeout_budget() -> tuple[str, tuple[int, int], str]:
    """Which model the time budget is sized for, and why.

    Returns ``(model, profile, source)``.

    Why this exists
    ---------------
    settings.py derives every deadline from ``timeout_profile_for(PLAN_V2_MODEL)``
    and its docstring claims the budget therefore "can never be silently
    mismatched to the running model". That is false: PLAN_V2_MODEL is an env var,
    while the model that actually authors the plan is
    ``llm_provider_configs.default_model`` of the highest-priority enabled row.
    Two independent sources of truth, and they were already out of step in
    production — PLAN_V2_MODEL said ``claude-opus-4-8`` while every generated
    plan reported ``__meta.model == "gpt-5.5"``.

    The dangerous shape is a CONFIGURED model with a SMALLER profile than the
    RUNNING one: the watchdog silently shrinks under a model that needs the full
    budget, and the longest plans start dying on JOB_TIMEOUT with nothing
    explaining why. It was harmless until now only by luck, because an unknown
    model falls through to the largest profile.

    The root fix is to stop deriving from the env var and derive from the model
    that will actually run. An explicit ops override still wins — that is a
    deliberate human decision, not drift — and says so via ``source``.

    It sizes the job watchdog's starting point; the three-layer budget then
    bounds it (``candidate_three_stage_budget``).
    """
    settings = get_plan_v2_settings()
    configured = settings.PLAN_V2_MODEL

    # Ask settings what it DERIVED, not what pydantic thinks was "set".
    # `model_fields_set` is useless here: _derive_timeouts_from_model assigns the
    # field when it is None, which adds it to that set, so every deployment read
    # as an operator override and this whole path stayed dormant. Caught live on
    # 2026-07-26 — budget_source reported "env_override" on an app that has no
    # PLAN_V2_*_TIMEOUT_SECONDS setting at all.
    if "PLAN_V2_OUTCOME_TIMEOUT_SECONDS" not in settings.derived_timeout_fields:
        return configured, timeout_profile_for(configured), "env_override"

    # A value that no longer matches what derivation produced was assigned after
    # the fact — an ops hot-patch or a test pinning a short deadline. Deriving
    # over the top of it would silently discard a deliberate choice, so it is
    # treated exactly like an env override.
    if settings.was_assigned_after_derivation("PLAN_V2_OUTCOME_TIMEOUT_SECONDS"):
        return configured, timeout_profile_for(configured), "runtime_override"

    try:
        running = active_primary_model()
    except Exception:
        # Never let budget resolution break a generation, and never name a
        # model nobody routed to (ledger LM-19): the configured PLAN_V2_MODEL is
        # a guess about the authoring model, and the job's record said it as
        # fact. An unreadable route is recorded as "unknown"; the budget takes
        # the default (largest) profile, as for any model without one.
        logger.warning("active_primary_model_failed routed_model=unknown", exc_info=True)
        running = ""

    if not running:
        return UNKNOWN_ROUTED_MODEL, timeout_profile_for(UNKNOWN_ROUTED_MODEL), "routed_model_unknown"
    return running, timeout_profile_for(running), "actual_model"


UNKNOWN_ROUTED_MODEL = "unknown"


def _log_generation_condition(job_id: str, condition: dict[str, Any]) -> None:
    """Say what the generation's own condition record found, and only then "clean".

    `generation_condition_clean` was logged whenever `violations` was empty,
    so paid work nobody received and calls beyond one per layer read as clean
    on 23 of 23 staging jobs (C2-1). Waste is now its own WARNING line.
    """
    llm = condition.get("llm", {}) or {}
    violations = condition.get("violations") or []
    waste = condition.get("waste") or []
    if violations:
        logger.error(
            "generation_contract_violated job_id=%s violations=%s waste=%s "
            "physical_calls=%s by_logical_call=%s llm_fraction=%s",
            job_id,
            violations,
            waste,
            llm.get("physical_calls"),
            llm.get("by_logical_call"),
            (condition.get("timing", {}) or {}).get("llm_fraction_of_run"),
        )
    elif waste:
        logger.warning(
            "generation_condition_paid_waste job_id=%s waste=%s physical_calls=%s cost_usd=%s",
            job_id,
            waste,
            llm.get("physical_calls"),
            llm.get("cost_usd"),
        )
    else:
        logger.info(
            "generation_condition_clean job_id=%s physical_calls=%s",
            job_id,
            llm.get("physical_calls"),
        )


def _self_check(meta: dict[str, Any]) -> dict[str, Any]:
    """Assert the self-reports, in-process, on EVERY generation.

    Why this exists
    ---------------
    `language` states a condition, but nothing ever CHECKED it. That left the
    last mile to a human reading JSON, which is exactly how every defect in this
    feature has been found so far — by eye, by luck, one job at a time. A
    description nobody evaluates is not an assertion: `language.consistent`
    false (the script actually drifted) sat in a job result for hours.

    The incumbent's `budget` report is gone (review M7): it compared the sum of
    every call's latency with the per-call ceiling, so a slow but healthy
    three-layer plan was escalated as `plan_self_check_failed`. The
    three-layer budget is enforced by the watchdog and the per-stage deadlines.

    This collapses them to one boolean a caller can assert without knowing the
    internals, and logs a warning when it trips so a violation surfaces in app
    logs instead of waiting to be read out of a job row. It only ever REPORTS —
    a clean plan is never withheld because a meta-check is unhappy.
    """
    violations: list[dict[str, Any]] = []

    lang = meta.get("language") or {}
    # `consistent` is absent on legacy call sites (cmd is None); absence is not
    # a violation, only an explicit False is.
    if lang.get("consistent") is False:
        violations.append({"code": "language_inconsistent", "detail": lang.get("mismatches")})

    result = {
        "ok": not violations,
        "violations": violations,
        # Names what was actually evaluated, so "ok": true can never be read as
        # "everything is fine" when a report was simply missing.
        "checked": ["language"] if meta.get("language") else [],
    }
    if violations:
        logger.warning(
            "plan_self_check_failed violations=%s",
            [v["code"] for v in violations],
        )
    return result


def _plan_language(outcome: GenerationOutcome, cmd: GeneratePlanCommand | None) -> str:
    """The language the plan BODY is written in, normalised to a PlanLanguage value.

    The plan is written for the patient, so this follows the plan's own language,
    not the clinician's.
    """
    for candidate in (
        getattr(getattr(outcome, "plan", None), "output_language", None),
        getattr(cmd, "output_language", None) if cmd is not None else None,
    ):
        if candidate is None:
            continue
        value = getattr(candidate, "value", candidate)
        if isinstance(value, str) and value.strip():
            return PlanLanguage.from_str(value).value
    return ""


def _outcome_to_result(
    outcome: GenerationOutcome, *, ledger_id: Any = None, cmd: GeneratePlanCommand | None = None
) -> dict[str, Any]:
    """Build the public job result. `to_api_dict()` withholds the exercise
    fields in entities.API_WITHHELD_EXERCISE_FIELDS; evidence PMIDs and each
    interaction's tier are served to the doctor (ledger C8-7). The audit
    counts are surfaced under `__meta` for ops + Stage J admin oracle."""
    public = outcome.plan.to_api_dict()
    # Uzbek Latin spells oʻ and gʻ with U+02BB and the tutuq belgisi with U+02BC.
    # Measured on four plans from the deployed system: 288, 316, 254 and 305
    # ASCII apostrophes each and ZERO correct letters, in clinical text a doctor
    # and a patient read. The interface was corrected to the real letters, so the
    # plan body disagreed with the screen around it and a word search found one
    # spelling or the other.
    #
    # Deterministic rather than prompted: prompting is probabilistic, costs
    # tokens on every call, and the result would still have to be checked. This
    # rewrites characters only, never clinical meaning, and only for Uzbek Latin
    # — Cyrillic has no such letters, and in English and Russian an apostrophe is
    # punctuation.
    uzbek_latin = _plan_language(outcome, cmd) == "uz"
    audit = outcome.plan.audit_meta()
    verdict = audit["verdict"]
    is_actionable = outcome.plan.is_actionable
    result = {
        **public,
        "verdict": verdict,
        # Always True (invariant #1). The content-driven signal is escalation_*.
        "requires_doctor_review": outcome.requires_doctor_review,
        "is_actionable": is_actionable,
        "escalation_level": outcome.escalation_level,
        "escalation_reasons": outcome.escalation_reasons,
        # Explicit AI-generation disclosure so the doctor UI always shows an
        # "AI-generated — review & edit before use" banner/button. Structured +
        # PHI-free; `code` drives the trilingual label client-side. Honesty
        # requirement: a plan is a doctor-editable AI draft, never final on its own.
        "ai_disclosure": {
            "ai_generated": True,
            "requires_clinician_review": True,
            "editable": True,
            "code": "ai_generated_review_required",
        },
        "__meta": {
            "input_tokens": outcome.llm_input_tokens,
            "output_tokens": outcome.llm_output_tokens,
            "cache_read_tokens": outcome.llm_cache_read_tokens,
            "estimated_cost_usd": float(outcome.estimated_cost_usd),
            "ai_suggested_exercise_count": outcome.ai_suggested_exercise_count,
            # One interaction origin, retrieved evidence: no tier is advertised (SAF-C).
            "drug_interactions": audit["drug_interactions"],
            "verdict": verdict,
            "is_actionable": is_actionable,
            "escalation_level": outcome.escalation_level,
            "escalation_reasons": outcome.escalation_reasons,
            "model": outcome.llm_model,
            # §22.11: names the tier substitution when a deadline blowout was
            # recovered by downgrading the authoring call. None otherwise.
            "tier_downgraded_from": getattr(outcome, "tier_downgraded_from", None),
            "provider": outcome.llm_provider,
            "safety": outcome.safety_meta or {},
            "evidence_ledger_id": str(ledger_id) if ledger_id else None,
            # Per-exercise provenance (registry exercise_id, origin, evidence PMIDs)
            # so it SURVIVES to approval/persistence — to_api_dict withholds the
            # registry id from the public phases (evidence PMIDs stay served), which
            # was silently losing every registry exercise's id (persisted as "") and
            # its video link. The plan writer reads this.
            "exercise_provenance": outcome.plan.exercise_provenance(),
            # Self-declared language condition — see _language_self_report.
            # Omitted only when the command is unavailable (legacy call sites),
            # never faked: a missing block is honest, a fabricated one is not.
            **(
                {
                    "language": _language_self_report(
                        cmd,
                        public,
                        verdicts=(getattr(outcome, "artifact", None) or {}).get("verdicts"),
                        withheld=(getattr(outcome, "artifact", None) or {}).get("withheld"),
                        presentation=_artifact_presentation(getattr(outcome, "artifact", None)),
                    )
                }
                if cmd is not None
                else {}
            ),
            "routing": outcome.routing_meta or {},
            "completed_at": datetime.now(timezone.utc).isoformat(),
        },
    }
    # Evaluate the self-reports rather than merely emitting them. Computed last,
    # over the assembled block.
    result["__meta"]["self_check"] = _self_check(result["__meta"])

    # R-0b: A SELF-REPORTED FAILURE MUST REACH SOMEBODY.
    #
    # `_self_check` computed violations, set ok=False and wrote a log warning —
    # and stopped there. A plan could therefore be DELIVERED while declaring
    # itself non-compliant, with nothing on the doctor's screen saying so; the
    # only trace was a log line in a stream nobody watches. Computing a
    # condition correctly and routing it nowhere is the failure this whole audit
    # is about.
    #
    # Raised as an escalation reason on the plan itself, so the clinician who
    # approves it is told. Deliberately NOT fatal: the violations are
    # self-reporting defects (a stale budget config, a drifted language
    # report), not evidence that the clinical content is wrong, and discarding a
    # sound plan over them would trade one silent failure for a louder one.
    _check = result["__meta"]["self_check"]
    if not _check.get("ok"):
        _reasons = list(result["__meta"].get("escalation_reasons") or [])
        _reasons.append(
            {
                "code": "plan_self_check_failed",
                "count": len(_check.get("violations") or []),
            }
        )
        result["__meta"]["escalation_reasons"] = _reasons
        if result["__meta"].get("escalation_level") == "routine":
            result["__meta"]["escalation_level"] = "escalated"
        # THE FIELDS THE DOCTOR'S SCREEN READS (C6-1). The job views and the
        # job list read the top-level escalation fields; written only under
        # `__meta`, this escalation reached nobody. Approval separately waits
        # for the doctor's recorded review (approval_use_case.self_check_*).
        result["escalation_reasons"] = list(result["__meta"]["escalation_reasons"])
        result["escalation_level"] = result["__meta"]["escalation_level"]
    # The whole result, not just the plan body: exercise_provenance carries the
    # same exercise names, and leaving those raw made the provenance record and
    # the plan disagree about how a word is spelled. Identifiers and URLs are
    # skipped inside the walk.
    if uzbek_latin:
        result = normalise_uzbek_latin_tree(result)
    # THE SIGNED ARTIFACT, persisted once (§8.3) and attached AFTER the walk
    # above: rewriting one apostrophe in it breaks its signature, and approval
    # would refuse every Uzbek-Latin plan as tampered. Server-owned and
    # operator-only: approval_use_case restores the stored __meta over any edit,
    # the job routes (`/jobs/{id}`, `/jobs/{id}/original`) strip it through
    # `_clinical_result_view`, and the plan writer never copies it into
    # `rehab_plans.ai_raw_response`, which `/plans/{id}/full` returns whole.
    if getattr(outcome, "artifact", None):
        result["__meta"]["artifact"] = outcome.artifact
    return result
