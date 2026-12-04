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
from datetime import datetime, timezone
from typing import Any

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
    language_mismatch_paths,
    observed_script,
    script_mismatch_paths,
    mixed_script_words,
    walk_prose_fields,
)
from app.features.plan_generation.infrastructure.ledger_writer import write_ledger_entry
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
# The idle poll. Enqueue (schedule_job) and every finished generation wake the
# loop at once; this bounds how long a job enqueued on ANOTHER process waits.
# ponytail: per-process wake only. PostgreSQL LISTEN/NOTIFY would make
# cross-process claims instant; add it if the concurrency gate's queue p95
# exceeds 5 s.
_IDLE_POLL_SECONDS = 5.0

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


def _db_unreachable(exc: BaseException) -> bool:
    """Evidence the database could not be reached, not that it refused a statement:
    a connection-class failure (is_db_outage), a pool checkout that timed out,
    or a connection found dead."""
    from sqlalchemy.exc import DisconnectionError
    from sqlalchemy.exc import TimeoutError as PoolTimeout

    return isinstance(exc, (PoolTimeout, DisconnectionError)) or is_db_outage(exc)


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


# How often `_sweep_loop` re-runs the restart-recovery sweep.
#
# Recovery used to run at STARTUP ONLY (app/main.py:350 is its single caller).
# That covers a job whose PROCESS died, and nothing else: a job whose worker
# task died while the process lived on -- an unhandled error in the dispatcher,
# a task dropped on the floor, an owner that lost its claim -- keeps its
# `running` row with nothing running it until the next deploy. Nothing else
# sweeps: the read-path reaper that fired only when the OWNING doctor polled
# that one job is gone (P2-T8), so this sweep is the only recovery path.
# Hard job ceiling in every language. Measured succeeded p95 is 476 s on the
# pre-2026-09-03 chain; the capped route tables bring the worst stage sum
# under this, and a stage that cannot fit what remains is refused before it
# is issued rather than killed mid-call after $1.5 (audit C-C7).
_JOB_WATCHDOG_CEILING_S = 900

_STUCK_SWEEP_INTERVAL_SECONDS = 60.0

# A sweep that hangs must not hang the sweep loop. `_sweep_stuck_jobs` runs
# table scans and the approval repair against Postgres, and once blocked on a
# lock inside the dispatch loop, stopping dispatch with it. It has its own task
# now (`_sweep_loop`); this bound abandons a hung sweep so the next interval can
# run. The abandoned executor thread still finishes on its own.
_STUCK_SWEEP_TIMEOUT_SECONDS = 30.0

# Last time the poll reported what it saw (see _dispatcher_loop).
_LAST_DISPATCH_REPORT = 0.0


def start_job_dispatcher() -> None:
    """Start this process's dispatcher and its recovery sweep (idempotent)."""
    global _DISPATCHER_TASK, _SWEEP_TASK
    if _DISPATCHER_TASK is None or _DISPATCHER_TASK.done():
        _DISPATCHER_TASK = asyncio.create_task(_dispatcher_loop())
    if _SWEEP_TASK is None or _SWEEP_TASK.done():
        _SWEEP_TASK = asyncio.create_task(_sweep_loop())


async def stop_job_dispatcher() -> None:
    """Stop the dispatcher and the sweep, so shutdown drains without new claims."""
    loops = [task for task in (_DISPATCHER_TASK, _SWEEP_TASK) if task is not None]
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


def _policy_allows_claims() -> bool:
    """Whether this pass may claim: only while the signed policy loads (review I1).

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
        require_generation_policy()
    except Exception as exc:  # any unloadable bundle holds, e.g. JSON that is not an object
        if _POLICY_HOLD != type(exc).__name__:
            _POLICY_HOLD = type(exc).__name__
            logger.error(
                "plan_job_dispatch_held reason=clinical_policy_unavailable error=%s",
                _POLICY_HOLD,
            )
        return False
    if _POLICY_HOLD is not None:
        _POLICY_HOLD = None
        logger.warning("plan_job_dispatch_resumed reason=clinical_policy_loaded")
    return True


def _candidate_case_text(cmd) -> str:
    """The case layer 1 reads: the submitted history plus the clinician's answers.

    A successor job created from the reconciliation form carries the doctor's
    addendum in `clinical_context_update`. The incumbent folds it into the
    case; the candidate branch passed the original history alone, so a hold
    could never converge. The addendum is labelled with its own source id,
    which `_candidate_source_ids` already supplies.
    """
    text = str(cmd.case_history_text or "")
    for source in _candidate_snapshot_sources(cmd):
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


def _candidate_source_ids(cmd) -> list[str]:
    """The ids layer 1 may cite, which are the ones the server supplied.

    The case arrives as one narrative today, so it is one source. When the
    record supplies structured facts each carries its own id and this widens;
    what must never happen is a fact citing an id nobody supplied, which the
    deterministic gate refuses.
    """
    return list(_candidate_source_texts(cmd))


def _candidate_source_texts(cmd) -> dict[str, str]:
    """Exact text behind each narrative source actually supplied to intake.

    Reconciliation is its own source, not part of the original history for
    quote validation. Match the admission condition in `_candidate_case_text`:
    an update is attested here only on a successor job with a parent. Existing
    No citable ID exists without its exact text in this mapping.
    """
    texts = {"case_history": str(cmd.case_history_text or "")}
    if getattr(cmd, "context_resolution_parent_job_id", None) and cmd.clinical_context_update:
        texts["clinical_context_update"] = str(cmd.clinical_context_update)
    texts.update(
        {source["source_id"]: source["text"] for source in _candidate_snapshot_sources(cmd)}
    )
    return texts


def _candidate_snapshot_sources(cmd) -> list[dict[str, Any]]:
    snapshot = getattr(cmd, "patient_context_snapshot", None)
    from app.features.plan_generation.infrastructure.patient_context_snapshot import (
        snapshot_sources,
    )
    from app.features.plan_generation.domain.errors import ClinicalDocumentUnavailable
    from app.features.plan_generation.domain.source_documents import attached_document_ids

    sources = snapshot_sources(
        snapshot, patient_id=cmd.patient_id, clinic_id=cmd.clinic_id, doctor_id=cmd.doctor_id
    )
    expected = attached_document_ids(
        getattr(cmd, "document_id", None), getattr(cmd, "document_ids", None)
    )
    available = {source["source_id"] for source in sources if source["text"].strip()}
    if any(f"document:{document_id}" not in available for document_id in expected):
        # Older jobs can carry an attachment ID without its source bytes. Do
        # not omit it or read a changed document after the durable episode was
        # captured. Fail before any provider dispatch so it can be resubmitted.
        raise ClinicalDocumentUnavailable(
            "The attached clinical document is missing from this generation's source snapshot; submit a fresh generation with the document."
        )
    return sources


def _queued_jobs() -> list[tuple[str, int]]:
    from sqlalchemy import func as sa_func

    from app.models.plan_generation_job import PlanGenerationJob

    db = SessionLocal()
    try:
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
        rows = (
            db.query(PlanGenerationJob.id, PlanGenerationJob.clinic_id)
            .outerjoin(running, running.c.clinic_id == PlanGenerationJob.clinic_id)
            .filter(PlanGenerationJob.status == "queued", PlanGenerationJob.worker_id.is_(None))
            .order_by(clinic_rank, PlanGenerationJob.created_at, PlanGenerationJob.id)
            .limit(20)
            .all()
        )
        # Ids and tenants only. Whole rows decrypted every request payload,
        # result and checkpoint of every queued job on every tick (A-DB-3);
        # _run_job reads the payload of the one job it actually starts.
        # `clinic_id` is the durable row's, never a request body's.
        return [(str(job_id), int(clinic_id)) for job_id, clinic_id in rows]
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

    No new mechanism: `recover_orphaned_jobs` is the same function startup calls,
    with the same ownership and heartbeat evidence and the same MAX_ATTEMPTS
    budget, and `recover_stuck_approvals` is the approving-claim repair beside
    it. This only gives them a clock.

    `schedule` records ids instead of calling `schedule_job`: this runs in an
    executor thread, and `schedule_job` sets an `asyncio.Event`, which is not
    thread-safe. Nothing is lost by recording — `schedule_job` discards both of
    its arguments and only wakes the dispatcher, which `_sweep_loop` does from
    the event loop whenever this re-queued anything.

    `running` only, unlike the startup sweep: `queued` + unowned is exactly what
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
        approvals = recover_stuck_approvals(db)
        from app.services.generation_notifications import reconcile_completion_notices

        notices = reconcile_completion_notices(db.get_bind())
        return {
            "resumed": resumed,
            "failed": failed,
            "approvals_completed": list(approvals.completed),
            "approvals_released": list(approvals.released),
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


async def _dispatcher_loop() -> None:
    global _LAST_DISPATCH_REPORT, _DB_ERROR_CRASHES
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
            try:
                queued = await asyncio.wait_for(db_in_thread(_queued_jobs), timeout=15.0)
            except TimeoutError:
                _note_db_failure()
                logger.error("plan_job_queue_poll_timed_out after 15s - retrying next tick")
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
                logger.info(
                    "plan_job_dispatch_poll queued=%d inflight=%d max_inflight=%d "
                    "dispatched_ids=%d db_error_crashes=%d",
                    len(queued),
                    len(_INFLIGHT_TASKS),
                    _max_inflight(),
                    len(_DISPATCHED_IDS),
                    _DB_ERROR_CRASHES,
                )
                _DB_ERROR_CRASHES = 0
            for crashed_id in [key for key, until in _CRASHED_UNTIL.items() if until <= _now]:
                del _CRASHED_UNTIL[crashed_id]

            if queued and not _policy_allows_claims():
                queued = []
            for job_id, clinic_id in queued:
                if job_id in _DISPATCHED_IDS or job_id in _CRASHED_UNTIL:
                    continue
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
                if len(_INFLIGHT_TASKS) >= _max_inflight():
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
                if _INFLIGHT_BY_CLINIC.get(clinic_id, 0) >= _max_inflight_per_clinic():
                    _note_clinic_throttled(clinic_id)
                    continue
                _clear_clinic_throttle(clinic_id)
                _DISPATCHED_IDS.add(job_id)
                _INFLIGHT_BY_CLINIC[clinic_id] = _INFLIGHT_BY_CLINIC.get(clinic_id, 0) + 1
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
                ) -> None:
                    _INFLIGHT_TASKS.discard(completed)
                    _TASK_BY_JOB.pop(dispatched_id, None)
                    _DISPATCHED_IDS.discard(dispatched_id)
                    remaining = _INFLIGHT_BY_CLINIC.get(dispatched_clinic, 0) - 1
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
            failures = 0
            try:
                await asyncio.wait_for(_DISPATCH_WAKE.wait(), timeout=_IDLE_POLL_SECONDS)
            except TimeoutError:
                pass
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            _note_db_failure(exc)
            now = time.monotonic()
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
            await asyncio.sleep(_DISPATCH_BACKOFF_S[min(failures, len(_DISPATCH_BACKOFF_S) - 1)])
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
                    "approvals_released=%s notices_recovered=%s notices_deferred=%s",
                    len(swept["resumed"]),
                    len(swept["failed"]),
                    len(swept["approvals_completed"]),
                    len(swept["approvals_released"]),
                    swept["notices_recovered"],
                    swept["notices_deferred"],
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
    task.cancel()
    logger.info("generation_cancelled_in_process job_id=%s", job_id)
    return True


async def _heartbeat_loop(job_id: str, owner: asyncio.Task | None = None) -> None:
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
            heartbeat_db.close()
        if not still_ours:
            # We no longer own this row (reclaimed, cancelled, or requeued).
            logger.warning("plan_job_heartbeat_lost_ownership job_id=%s", job_id)
            # Stop the generation too, not just the beat. `report()` only
            # reaches this conclusion at a stage boundary, and a single
            # frontier-tier authoring call can run for minutes between two of
            # them -- all of it billed for a plan this process may no longer
            # write.
            target = owner if owner is not None else _TASK_BY_JOB.get(job_id)
            if target is not None and not target.done():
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


_PAYLOAD_UNREADABLE = "JOB_PAYLOAD_UNREADABLE"


async def _fail_unreadable_job(job_id: str, exc: BaseException) -> None:
    """Fail a job whose stored request cannot be read.

    This happens before the claim, where `_run_job_inner`'s handler cannot fail
    the job, and a row left `queued` would be polled, dispatched and fail again
    forever. The caller re-raises, so the task still ends as crashed.
    """
    fail_db = SessionLocal()
    try:
        failed = await SqlJobRepo(fail_db).fail_unclaimed(
            job_id=job_id,
            code=_PAYLOAD_UNREADABLE,
            message="The stored request could not be read. Please submit the case again.",
            detail=type(exc).__name__,
        )
    finally:
        fail_db.close()
    if failed:
        _record_terminal_failure(job_id=job_id, code=_PAYLOAD_UNREADABLE, exc=exc)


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
        except Exception as exc:
            await _fail_unreadable_job(job_id, exc)
            raise
    # v1.1 Wave B: one span per generation attempt, carrying ONLY the opaque
    # business identity (generation_id, language). All other attributes are
    # dropped by the allowlist processor in app/core/telemetry.py, so this can
    # never grow into a clinical-payload export path.
    from app.core.telemetry import generation_span

    # POP, not get: GeneratePlanCommand is extra="forbid", so the transport
    # key must never reach model_validate — with .get() every generation
    # would fail command validation (caught by inspection before shipping).
    _carrier = payload.pop("__trace_context", None)
    with generation_span(
        job_id,
        payload.get("output_language"),
        carrier=_carrier,
    ):
        await _run_job_inner(job_id=job_id, payload=payload)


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
                    "PROVIDER_AUTH_FAILURE",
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
                    return (
                        "PROVIDER_AUTH_FAILURE",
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


async def _prior_physical_calls(db: Any, job_id: str) -> int:
    """All durable request reservations for this job, including manual retries.

    Pending requests count conservatively: a worker crash cannot prove that the
    provider never received a request. Unknown stage labels also consume budget.
    """
    from sqlalchemy import func

    from app.models.plan_generation_call import PlanGenerationCall

    def _count() -> int:
        return (
            db.query(func.count(PlanGenerationCall.id))
            .filter(
                PlanGenerationCall.job_id == job_id,
            )
            .scalar()
        )

    def _read() -> int:
        return int(_released(db, _count) or 0)

    # Fails closed (review M1): a read that counted 0 let a re-claim dispatch
    # past the cap. An outage is waited out; then the job ends
    # DATABASE_UNAVAILABLE, which a retry admits.
    return await retry_db_outage(lambda: db_in_thread(_read), label="plan_job_prior_calls")


# The evidence-ledger write that a displaced claim did not make.
_FENCED_OUT = object()


def _ledger_if_claim_current(db: Any, *, job_id: str, cmd: Any, outcome: Any) -> Any:
    """The evidence-ledger row, written only while this claim still owns the job.

    The ledger has no job key, so a displaced worker's row could never be told
    apart from the owner's afterwards (review F5). The FOR SHARE read holds the
    job row until write_ledger_entry commits, so no requeue lands in between. A
    test double that is not a Session has no claim to check.
    """
    if isinstance(db, Session) and not claim_is_current(db, job_id=job_id):
        db.rollback()
        return _FENCED_OUT
    return write_ledger_entry(db, cmd=cmd, outcome=outcome)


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

    async def report(step: str) -> None:
        stage_marks.append((step, time.monotonic()))
        try:
            still_running = await job_repo.update_progress(job_id=job_id, step=step)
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

        # The claim is what created this attempt, so it is what names it. Opened
        # here rather than before the claim so the number is the row's, not a
        # payload key's.
        _attempt_no = getattr(job_repo, "claimed_attempt", None) or await _claimed_attempt_no(
            db, job_id
        )
        from app.features.plan_generation.application.dispatch_budget import (
            MAX_PHYSICAL_CALLS_PER_JOB,
        )

        call_ledger.begin(
            job_id,
            _attempt_no,
            prior_physical_calls=await _prior_physical_calls(db, job_id),
            physical_call_cap=MAX_PHYSICAL_CALLS_PER_JOB,
        )

        # The beat is handed THIS task so it can abandon the run outright when
        # the claim is lost — see _heartbeat_loop. Passed explicitly rather than
        # looked up in _TASK_BY_JOB so it also works for a job started outside
        # the dispatcher (restart recovery, tests).
        heartbeat = asyncio.create_task(_heartbeat_loop(job_id, asyncio.current_task()))

        settings = get_plan_v2_settings()
        cmd = GeneratePlanCommand.model_validate(payload)
        # Size the watchdog for the model that will ACTUALLY author this plan,
        # not for whatever PLAN_V2_MODEL happens to say. An explicit ops override
        # still wins — see resolve_timeout_budget.
        # Provider configuration can wait for a pooled DB connection. Keep the
        # event loop free so requests and heartbeat tasks can release theirs.
        budget_model, budget_profile, budget_source = await db_in_thread(resolve_timeout_budget)
        timeout_s = (
            settings.PLAN_V2_OUTCOME_TIMEOUT_SECONDS
            if budget_source in ("env_override", "runtime_override")
            else budget_profile[0]
        )
        # THE WATCHDOG WAS SIZED FOR THE MODEL, NOT FOR THE WORK.
        #
        # resolve_timeout_budget answers "which model authors this plan", which
        # is a real question it answers well. It does not ask how much work the
        # plan IS. The same clinical content in Russian is ~1.67x the tokens of
        # the English one and takes about that much longer to produce, and this
        # deadline had no term for it -- the identical defect the output budget
        # had, in a second constant.
        #
        # Proven in sequence on production 2026-09-02: a Russian case died
        # LLM_TRUNCATED against an English-sized token budget; once the budget
        # matched the language it cleared claim_grounding and died JOB_TIMEOUT
        # against an English-sized deadline. Fixing one without the other only
        # moves the failure.
        #
        # An explicit ops override is left exactly as set -- an operator who
        # names a number means that number.
        # THE WATCHDOG IS NOT SCALED BY LANGUAGE ANY MORE. Scaling it produced a
        # 2,295 s ceiling for uz-Cyrl inside which one verification call was
        # issued with 960 s (audit C-C7). The job-level ceiling is a hard stop;
        # the per-call cap (candidate_budget.MAX_CALL_DEADLINE_S) bounds every
        # stage, and dispatch_budget refuses a stage that cannot fit the
        # remaining budget.
        timeout_s = min(int(timeout_s), _JOB_WATCHDOG_CEILING_S)
        if budget_source not in ("env_override", "runtime_override"):
            from app.features.plan_generation.application.candidate_budget import (
                opening_signal,
                worst_case_stage_deadline,
            )
            from app.features.plan_generation.application.dispatch_budget import (
                FINALIZATION_RESERVE_SECONDS,
            )

            signal = opening_signal(len(_candidate_case_text(cmd).split()))
            # SIZE THE LEASE FOR THE WORK THE RUN MAY DO, NOT FOR WHAT IS KNOWN
            # BEFORE IT STARTS. The opening signal has only the case length;
            # layer 1 may then classify the case complex, which multiplies every
            # later stage deadline by 1.5, and the run hands its lease back
            # mid-way through work that was going perfectly well (four jobs on
            # 2026-09-06 with a 273-316 s gap between created_at and started_at,
            # each equal to the first attempt's own latencies). The lease is
            # sized for the complex profile; the job ceiling below still bounds
            # it.
            timeout_s = min(
                _JOB_WATCHDOG_CEILING_S,
                int(
                    FINALIZATION_RESERVE_SECONDS
                    + sum(
                        worst_case_stage_deadline(stage, signal, language=cmd.output_language.value)
                        for stage in (
                            "assess_patient_context",
                            "author_grounded_rehabilitation_plan",
                            "verify_complete_artifact",
                        )
                    )
                ),
            )
            budget_source = "candidate_three_stage_budget"
        if budget_model != settings.PLAN_V2_MODEL:
            logger.info(
                "plan_budget_derived_from_running_model job_id=%s running=%s configured=%s "
                "outcome_timeout_s=%s source=%s",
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

        llm_provider = await db_in_thread(build_llm_provider)
        # The three-call pipeline's evidence cache is write-through (P1-T7).
        evidence_retriever = build_evidence_retriever(db, write_through=True)

        # The three-call pipeline writes every plan (A-CALL-3); there is no other path.
        try:
            from app.features.plan_generation.application.candidate_runner import (
                run_candidate_generation,
            )
            from app.features.plan_generation.infrastructure.candidate_checkpoint import (
                CheckpointEvidenceRetriever,
                CheckpointExerciseRepo,
                SqlCandidateCheckpoint,
            )

            candidate_policy = _candidate_policy()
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
                    timeout_s = max(1, min(int(timeout_s), int(remaining_wall)))
                    if remaining_wall <= FINALIZATION_RESERVE_SECONDS:
                        raise CandidateJobBudgetBoundary(
                            "The generation's bounded continuation time has expired."
                        )
            candidate_deadline = time.monotonic() + float(timeout_s)
            # THE PRODUCT DEADLINE, ON ONE CLOCK FROM THE EPISODE'S FIRST
            # DISPATCH (recovery_budget.generation_started_at): queue time is
            # capacity, not generation, and a resumed attempt keeps the clock.
            # The lease above bounds the worker; this bounds every provider
            # call: each is cut to what remains of it, and a repair or recheck
            # it cannot fund is withheld, never a failed job
            # (dispatch_budget.GENERATION_DEADLINE_SECONDS).
            from app.features.plan_generation.application.dispatch_budget import (
                generation_deadline_monotonic,
            )
            from app.features.plan_generation.jobs.recovery_budget import generation_started_at

            try:
                started_at = await db_in_thread(
                    lambda: _released(db, lambda: generation_started_at(db, job_id))
                )
            except Exception:  # noqa: BLE001 - an unreadable start is "now", never unbounded
                logger.warning("generation_deadline_start_unreadable job_id=%s", job_id)
                started_at = None
            generation_deadline = generation_deadline_monotonic(started_at)

            outcome = await asyncio.wait_for(
                run_candidate_generation(
                    llm=llm_provider,
                    evidence_retriever=CheckpointEvidenceRetriever(
                        evidence_retriever,
                        checkpoint,
                        job_deadline_monotonic=candidate_deadline,
                    ),
                    exercise_repo=CheckpointExerciseRepo(
                        SqlExerciseRepo(db),
                        checkpoint,
                        job_deadline_monotonic=candidate_deadline,
                    ),
                    policy=candidate_policy,
                    case_text=_candidate_case_text(cmd),
                    target_language=cmd.output_language.value,
                    source_ids=_candidate_source_ids(cmd),
                    source_texts=_candidate_source_texts(cmd),
                    subject=candidate_subject,
                    checkpoint=checkpoint,
                    report_progress=report,
                    job_deadline_monotonic=candidate_deadline,
                    generation_deadline_monotonic=generation_deadline,
                    accepted_withheld_label_lines=tuple(cmd.withhold_ambiguous_label_lines),
                    released_label_lines=tuple(cmd.release_ambiguous_label_lines),
                ),
                timeout=timeout_s,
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
            # displacement. Nothing can steal the row in the gap either: the
            # last beat is at most HEARTBEAT_INTERVAL_SECONDS old against a
            # HEARTBEAT_STALE_SECONDS ceiling six times larger.
            if heartbeat is not None:
                heartbeat.cancel()
                heartbeat = None

        await report("prepare_review")

        # Both generation implementations cross the same identity boundary.
        # The candidate deliberately leaves identity fields empty; model text
        # must never decide which Patient is named in the ledger or plan UI.
        from app.features.plan_generation.infrastructure.patient_identity import (
            bind_plan_patient_identity,
        )

        await db_in_thread(
            lambda: bind_plan_patient_identity(
                db, outcome.plan, patient_id=cmd.patient_id, clinic_id=cmd.clinic_id
            )
        )

        # Mandatory evidence-ledger gate: a patient-linked plan MUST have its
        # signed, append-only audit row committed BEFORE the job is marked
        # succeeded. The ledger write used to be best-effort (swallow + None), so
        # a plan could be offered for delivery with no durable audit trail. Now a
        # failure fails the job closed (LedgerWriteError -> DomainError handler ->
        # mark_failed); the doctor regenerates rather than receive an unauditable
        # plan. Case-history-only runs (patient_id is None) legitimately return
        # None and are NOT gated — there is no patient FK target to ledger.
        try:
            ledger_id = await db_in_thread(
                lambda: _ledger_if_claim_current(db, job_id=job_id, cmd=cmd, outcome=outcome)
            )
        except Exception as exc:
            logger.exception("evidence_ledger_write_failed job_id=%s", job_id)
            # A failed commit leaves the session needing rollback; clear it so the
            # mark_failed / audit_failure path below can reuse the same session.
            try:
                await db_in_thread(db.rollback)
            except Exception:
                pass
            if cmd.patient_id is not None:
                raise LedgerWriteError(
                    f"Evidence ledger could not be written for job {job_id}"
                ) from exc
            ledger_id = None
        else:
            if ledger_id is _FENCED_OUT:
                logger.warning(
                    "plan_v2_job_ledger_write_fenced_out job_id=%s attempt=%s",
                    job_id,
                    _attempt_no,
                )
                return
            if cmd.patient_id is not None and ledger_id is None:
                # Defensive: a patient-linked plan must never succeed without a
                # ledger id. write_ledger_entry only returns None for the
                # patient-less flow, so this is an invariant breach, not a skip.
                raise LedgerWriteError(
                    f"Evidence ledger returned no id for patient-linked job {job_id}"
                )

        _persisted = await job_repo.mark_succeeded(
            job_id=job_id,
            result=await db_in_thread(
                lambda: _outcome_to_result(outcome, ledger_id=ledger_id, cmd=cmd)
            ),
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
        logger.info(
            "plan_v2_job_done job_id=%s in=%d out=%d cost=%.4f ledger=%s",
            job_id,
            outcome.llm_input_tokens,
            outcome.llm_output_tokens,
            outcome.estimated_cost_usd,
            ledger_id or "skipped",
        )

        _succeeded = True

        # Completion notices are already durable in the same fenced commit.
        # Queued pushes recover independently; no post-result notification gap.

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
            # The existing claim/time ceiling is exhausted or ownership was
            # lost. mark_failed keeps its own owner fence; never buy a fresh job.
            await job_repo.mark_failed(
                job_id=job_id,
                code="CANDIDATE_JOB_BUDGET_EXHAUSTED",
                message="Generation reached its bounded worker recovery limit. Completed stages are retained for operator review.",
                detail="No next provider call was dispatched at the worker budget boundary.",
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
        # Pass the TimeoutError itself. Passing None returned before the span
        # block, so a timed-out generation produced an ERROR trace and NOTHING
        # in the `exceptions` table -- which is the alert surface this was added
        # to fill, and a watchdog timeout is exactly the failure an operator
        # most needs paged about.
        _record_terminal_failure(job_id=job_id, code="JOB_TIMEOUT", exc=sys.exc_info()[1])
        _fail_code = "JOB_TIMEOUT"
        _fail_msg = f"Generation exceeded {timeout_s}s."
        _recorded = await job_repo.mark_failed(
            job_id=job_id,
            code=_fail_code,
            message=_fail_msg,
            detail=f"job watchdog fired at {timeout_s}s (PLAN_V2_OUTCOME_TIMEOUT_SECONDS)",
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
        # Shutdown drain cancelled us. Deliberately NOT marked failed: the row is
        # released back to the queue by release_jobs_for_shutdown and the next
        # process resumes it. Marking it failed here would make the deploy
        # destroy the generation, which is the whole defect being fixed.
        logger.warning("plan_v2_job_cancelled_for_shutdown job_id=%s", job_id)
        raise
    except Exception:  # noqa: BLE001
        logger.error(
            "plan_v2_job_unexpected_error job_id=%s causes=%s",
            job_id,
            _cause_chain(sys.exc_info()[1]),
        )
        _fail_code = "UNEXPECTED_ERROR"
        _fail_msg = f"Unexpected error during plan generation. job_id={job_id}"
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
                    _fail_code = "PROVIDER_AUTH_FAILURE"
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
            try:
                from app.features.plan_generation.application.generation_condition import (
                    generation_condition,
                )

                _condition = await db_in_thread(lambda: generation_condition(db, job_id))
                _violations = _condition.get("violations") or []
                if _violations:
                    logger.error(
                        "generation_contract_violated job_id=%s violations=%s "
                        "physical_calls=%s by_logical_call=%s llm_fraction=%s",
                        job_id,
                        _violations,
                        _condition.get("llm", {}).get("physical_calls"),
                        _condition.get("llm", {}).get("by_logical_call"),
                        _condition.get("timing", {}).get("llm_fraction_of_run"),
                    )
                else:
                    logger.info(
                        "generation_condition_clean job_id=%s physical_calls=%s",
                        job_id,
                        _condition.get("llm", {}).get("physical_calls"),
                    )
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
        except Exception:
            logger.error(
                "plan_v2_usage_record_failed job_id=%s causes=%s",
                job_id,
                _cause_chain(sys.exc_info()[1]),
            )
        if heartbeat is not None:
            heartbeat.cancel()
        try:
            db.close()
        except Exception:
            pass
        # Released AFTER the session is closed: every write above -- the usage
        # rows, the terminal state, the ledger aggregate -- is this tenant's and
        # must be made under this tenant's context.
        if _clinic_token is not None:
            reset_current_clinic(_clinic_token)


from app.services.generation_notifications import _escalation_push_text as _escalation_push_text


def _language_self_report(cmd: GeneratePlanCommand, public: dict[str, Any]) -> dict[str, Any]:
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
    # The language the plan is STAMPED with must be the one we resolved, or every
    # downstream exact-key localisation table silently misses.
    if stamped != resolved.value:
        mismatches.append(f"stamped={stamped!r} != resolved={resolved.value!r}")
    # An explicit request must be honoured verbatim once canonicalised.
    if cmd.output_language_requested is not None:
        canonical = PlanLanguage.from_str(cmd.output_language_requested)
        if canonical is not resolved:
            mismatches.append(
                f"requested={cmd.output_language_requested!r} "
                f"resolved to {resolved.value!r}, expected {canonical.value!r}"
            )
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
    # Share the existing language gate's observation as well as its script
    # check. A full English sentence appended to Cyrillic prose has the right
    # dominant script and no mixed-language fragment for foreign_prose_words.
    # Do not invent another detector or change the clinical admission gate.
    language_paths = language_mismatch_paths(public, resolved)
    language_paths.extend(
        path for path, value in label_fields
        if language_mismatch_paths(
            {"localized_label": value, "untranslated_terms": declared}, resolved
        )
    )
    field_language_mismatches = [
        path for path in dict.fromkeys(language_paths) if path not in field_script_mismatches
    ]
    if field_language_mismatches:
        mismatches.append("wrong-language fields: " + ", ".join(field_language_mismatches[:8]))

    return {
        "requested": cmd.output_language_requested,
        "source": cmd.output_language_source,
        "resolved": resolved.value,
        "stamped": stamped,
        "expected_script": expected,
        "observed_script": observed,
        # Named separately from the mismatch strings so a caller can act on the
        # words themselves without parsing prose.
        "foreign_prose_words": foreign,
        # Words containing BOTH scripts: corrupted, not untranslated.
        "mixed_script_words": broken,
        "field_script_mismatches": field_script_mismatches,
        "field_language_mismatches": field_language_mismatches,
        "consistent": not mismatches,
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
        # Never let budget resolution break a generation: an unreachable
        # provider table falls back to the configured model, which is the
        # behaviour that existed before this function.
        logger.warning("active_primary_model_failed using_configured_model", exc_info=True)
        running = ""

    if not running:
        return configured, timeout_profile_for(configured), "configured_model_unknown_actual"
    return running, timeout_profile_for(running), "actual_model"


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
    """Build the public job result. Internal entity fields (`exercise_id`,
    `ai_suggested`, `source`) are stripped via `to_api_dict()`. The audit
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
            "deterministic_drug_interactions": audit["deterministic_drug_interactions"],
            "ai_extension_drug_interactions": audit["ai_extension_drug_interactions"],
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
            # so it SURVIVES to approval/persistence — to_api_dict strips these from
            # the public phases, which was silently losing every registry exercise's
            # id (persisted as "") and its video link. The plan writer reads this.
            "exercise_provenance": outcome.plan.exercise_provenance(),
            # Self-declared language condition — see _language_self_report.
            # Omitted only when the command is unavailable (legacy call sites),
            # never faked: a missing block is honest, a fabricated one is not.
            **({"language": _language_self_report(cmd, public)} if cmd is not None else {}),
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
