"""
Granular Health Check Endpoints (INFRA-001)
===========================================
Provides production-style readiness, liveness, and per-subsystem
health probes in addition to the existing /health endpoint in main.py.

Endpoints:
  /health/ready  — Readiness probe (DB + Redis + exercise cache)
  /health/live   — Liveness probe (process alive, no dependency checks)
  /health/db     — Database: connection test + pool stats + query latency
  /health/redis  — Redis: ping + memory info + mode
  /health/llm    — LLM providers: circuit breaker status per provider

Response format (all except /health/live):
  {"status": "ok|degraded|error", "latency_ms": N, "details": {...}}
"""

import hmac
import logging
import os
import time
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy import text

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Health"])


def _probe_authorized(x_internal_probe: Optional[str]) -> bool:
    """Return True if the caller presented the internal-probe secret.

    Detailed health endpoints leak infrastructure internals (DB pool stats, Redis
    memory/mode, LLM provider circuit-breaker states) that must not be exposed to
    anonymous callers (SEC-005). They are gated on the same shared secret used for
    the internal cron route (``settings.CRON_SECRET``), supplied via the
    ``X-Internal-Probe`` header and compared in constant time. Liveness
    (``/health/live``) stays public; ``/health/ready`` stays reachable for deploy
    orchestrators but returns only bare status (no ``details``) without the secret.
    """
    from app.core.config import settings

    secret = settings.CRON_SECRET
    if not secret or not x_internal_probe:
        return False
    return hmac.compare_digest(str(x_internal_probe), str(secret))


def _require_internal_probe(
    x_internal_probe: Optional[str] = Header(default=None, alias="X-Internal-Probe"),
) -> None:
    """FastAPI dependency: reject callers without the internal-probe secret (403)."""
    if not _probe_authorized(x_internal_probe):
        raise HTTPException(status_code=403, detail="Forbidden")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------



def _ms_since(start: float) -> int:
    """Milliseconds elapsed since *start* (time.monotonic value)."""
    return int((time.monotonic() - start) * 1000)


def _check_db() -> Dict[str, Any]:
    """Test database connectivity and return pool stats + query latency."""
    from app.db.database import engine, get_pool_status

    t0 = time.monotonic()
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    latency_ms = _ms_since(t0)

    pool_stats = get_pool_status()
    return {"latency_ms": latency_ms, "pool": pool_stats}


def _check_redis() -> Dict[str, Any]:
    """Ping Redis and return memory info + current mode."""
    if not os.getenv("REDIS_URL"):
        # Not configured is not the same fact as unreachable (P2-T11 fix
        # round 1): production has no REDIS_URL at all, and "unavailable" read
        # identically to a genuine outage on this probe. Never dial or even
        # ask the rate limiter's mode when there is nothing to ask about.
        return {"mode": "not_configured", "ping": "not_configured"}

    from app.core.rate_middleware import get_rate_limiter_mode

    mode = get_rate_limiter_mode()
    result: Dict[str, Any] = {"mode": mode}

    if mode == "disabled":
        result["ping"] = "skipped"
        return result

    # Try to get a Redis client and ping it
    try:
        from app.services.circuit_breaker import get_redis_client_for_cb

        client = get_redis_client_for_cb()
        if client is None:
            result["ping"] = "unavailable"
            return result

        t0 = time.monotonic()
        client.ping()
        result["latency_ms"] = _ms_since(t0)
        result["ping"] = "ok"

        # Memory info (safe subset)
        try:
            mem = client.info("memory")
            result["memory"] = {
                "used_memory_human": mem.get("used_memory_human", "unknown"),
                "used_memory_peak_human": mem.get("used_memory_peak_human", "unknown"),
            }
        except Exception:
            result["memory"] = "unavailable"
    except Exception as exc:
        result["ping"] = "error"
        result["error"] = str(exc)[:200]

    return result


def _check_exercise_cache() -> Dict[str, Any]:
    """Check whether the exercise registry cache is populated, and how much of it
    is actually playable.

    WHY VIDEO COUNTS ARE HERE. The video pipeline has several ways to be silently
    half-broken -- VIDEO_BASE_URL unset, a linkage run that committed but exited
    non-zero, a SAS that expired -- and every one of them leaves the platform
    reporting "ok" while patients see no videos. On 2026-07-25 a linkage run
    linked all 1,014 rows and *then* crashed on a bad refresh_cache() call; the
    only evidence was a stack trace in the container log. Nothing asserted the
    outcome, so it was found by reading logs rather than by testing.

    Making the system state its own condition on every request turns that class
    of defect into an assertion: `videos_verified` is the number a probe or an
    uptime check can pin. `video_host_configured` distinguishes "no host yet"
    from "host set but nothing linked" -- two failures that look identical from
    the outside and have completely different fixes.
    """
    from app.core.config import get_settings
    from app.services.db_exercise_registry import get_stats as _reg_stats

    stats = _reg_stats()
    total = stats.get("total", 0)
    # Counted in get_stats() off the cached to_dict(), so it is the same
    # has_video every consumer sees -- not a second, drifting definition.
    verified = stats.get("videos_verified", 0)

    settings = get_settings()
    return {
        "loaded": total > 0,
        "count": total,
        "videos_verified": verified,
        "video_coverage_pct": (
            round(100.0 * verified / total, 1) if total and verified >= 0 else 0.0
        ),
        "video_host_configured": bool(getattr(settings, "VIDEO_BASE_URL", "")),
        "video_query_configured": bool(getattr(settings, "VIDEO_URL_QUERY", "")),
    }


def _check_llm_providers() -> Dict[str, Any]:
    """Return circuit breaker status for every configured LLM provider."""
    # PLAN_CHAIN_MARKER_health
    from app.services.llm_router import get_llm_router
    from app.services.circuit_breaker import get_all_provider_statuses
    from app.features.plan_generation.infrastructure.llm_factory import (
        get_plan_chain_status,
    )

    llm_router = get_llm_router()
    # Report BOTH provider surfaces: the shared router (used by 6 non-plan features)
    # and the plan-generation chain (its own breakers). Labeled so they are
    # distinguishable; a failure reading one must not blank the other.
    out: Dict[str, Any] = {"router": get_all_provider_statuses(llm_router._breakers)}
    try:
        out["plan_generation"] = get_plan_chain_status()
    except Exception:
        out["plan_generation"] = {"error": "plan_chain_status_failed"}
    return out


# A leaf with no breaker of its own and no provider-requested pause (rate_limit_retry_provider):
# dispatch is free. It is "not held", never reported as closed, and it is not an alarm.
_FREE_TO_DISPATCH = frozenset({"closed", "dispatch_not_held"})
# A process that has not generated yet has no chain to report: nothing is known, nothing is wrong.
_NOT_OBSERVED_ERRORS = frozenset({"plan_chain_not_built"})
UNREADABLE = "unreadable"


def provider_circuit_leaves(providers: Dict[str, Any]) -> Dict[str, str]:
    """Every provider leaf's state by dotted path, at any grouping depth. A node that reports it
    could not be read, or an empty plan chain, is a leaf in state UNREADABLE: unknown health is
    never evidence of a closed circuit (llm_factory.get_plan_chain_status)."""
    leaves: Dict[str, str] = {}

    def visit(node: Any, path: str) -> None:
        if not isinstance(node, dict):
            return
        state = node.get("state")
        if isinstance(state, str):
            leaves[path] = state
            return
        error = node.get("error")
        if error and error not in _NOT_OBSERVED_ERRORS:
            leaves[path or "error"] = UNREADABLE
        for key, child in node.items():
            visit(child, f"{path}.{key}" if path else str(key))

    visit(providers, "")
    if "plan_generation" in providers and not providers["plan_generation"]:
        leaves["plan_generation"] = UNREADABLE
    return leaves


def held_provider_circuits(providers: Dict[str, Any]) -> list[str]:
    """The leaves that are actually stopping dispatch (one definition for both health routes)."""
    return sorted(path for path, state in provider_circuit_leaves(providers).items()
                  if state not in _FREE_TO_DISPATCH)


def _aggregate_provider_status(providers: Dict[str, Any]) -> str:
    """Summarize provider circuits regardless of their grouping depth.

    ``_check_llm_providers`` returns two named groups (the shared router and the
    plan-generation chain), while each leaf is the actual provider circuit.  The
    aggregate must therefore inspect leaf ``state`` values instead of treating
    the groups themselves as circuits.
    """
    # The independent plan provider is not certified by the shared router's circuits:
    # the walker keeps unknown status, even for older adapters returning {}.
    states = list(provider_circuit_leaves(providers).values())
    if states and all(state in _FREE_TO_DISPATCH for state in states):
        return "ok"
    if any(state in _FREE_TO_DISPATCH for state in states):
        return "degraded"
    return "error"


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("/health/live", include_in_schema=False)
def health_live():
    """Liveness probe -- confirms the process is running. No dependency checks."""
    return {"status": "ok"}


@router.get("/health/ready", include_in_schema=False)
def health_ready(
    x_internal_probe: Optional[str] = Header(default=None, alias="X-Internal-Probe"),
):
    """
    Readiness probe (deploy gate) -- returns 200 when the subsystems the app
    needs to *serve* are operational: database + exercise cache.

    Stays reachable UNAUTHENTICATED so deploy orchestrators can gate traffic, but
    the per-subsystem ``details`` (latencies, counts, error strings, Redis state)
    are infrastructure internals and are only included for callers presenting the
    internal-probe secret (SEC-005). Anonymous callers get just ``{status,
    latency_ms}`` plus the same 200/503 code, which is all an orchestrator needs.

    Redis is REPORTED but NON-BLOCKING: it backs only rate limiting / the
    circuit breaker, which degrade gracefully to in-memory mode when Redis is
    down (the app keeps serving). The runtime restart probe (/health) likewise
    treats Redis as non-critical, so this gate matches it -- otherwise a Redis
    outage would block deploys while restart-looping nothing. Returns 503 only
    when a hard dependency (DB or exercise cache) is down.
    """
    start = time.monotonic()
    details: Dict[str, Any] = {}
    ready = True

    # 1. Database
    try:
        db_info = _check_db()
        details["database"] = "ok"
        details["db_latency_ms"] = db_info["latency_ms"]
    except Exception as exc:
        details["database"] = "error"
        details["db_error"] = str(exc)[:200]
        ready = False

    # 2. Redis -- reported but NON-BLOCKING (see docstring): the app degrades to
    #    in-memory rate limiting when Redis is down, so it must not gate readiness.
    try:
        redis_info = _check_redis()
        _redis_ping = redis_info.get("ping")
        if _redis_ping in ("ok", "skipped"):
            details["redis"] = "ok"
        elif _redis_ping == "not_configured":
            details["redis"] = "not_configured"
        else:
            details["redis"] = "unavailable"
    except Exception as exc:
        details["redis"] = "error"
        details["redis_error"] = str(exc)[:200]
    # intentionally no `ready = False` here -- Redis is non-critical for serving

    # 3. Exercise cache
    try:
        cache_info = _check_exercise_cache()
        if cache_info["loaded"]:
            details["exercise_cache"] = "ok"
            details["exercise_count"] = cache_info["count"]
        else:
            details["exercise_cache"] = "empty"
            ready = False
    except Exception as exc:
        details["exercise_cache"] = "error"
        details["cache_error"] = str(exc)[:200]
        ready = False

    # Inference backlog must be bounded before accepting new generation work.
    # Accepted receipt reads/recovery remain available while unconfigured.
    from app.features.plan_generation.infrastructure.admission import authoritative_capacity_configuration
    from app.db.database import app_engine
    try:
        with app_engine.connect() as connection:
            admission = authoritative_capacity_configuration(connection)
    except Exception:
        admission = {"configured": False, "authority": "database_unavailable"}
    details["generation_admission"] = admission
    if not admission["configured"]:
        details["generation_admission"]["code"] = "GENERATION_CAPACITY_NOT_CONFIGURED"
        ready = False

    status = "ok" if ready else "error"
    code = 200 if ready else 503

    # Infrastructure internals (latencies, counts, error strings, Redis state) are
    # only exposed to callers with the internal-probe secret (SEC-005). Anonymous
    # callers — including deploy orchestrators — get just status + the 200/503 code.
    # Dose receipt projection summary is ONLY evaluated for authorized internal probes
    # and uses an O(1) catalog/count check (never an unbounded registry/audit scan).
    body: Dict[str, Any] = {"status": status, "latency_ms": _ms_since(start)}
    if _probe_authorized(x_internal_probe):
        try:
            from app.services.registry_dose_receipt_projection import (
                dose_receipt_projection_health_summary,
            )
            with app_engine.connect() as connection:
                details["dose_receipt_projection"] = dose_receipt_projection_health_summary(
                    connection
                )
        except Exception as exc:
            details["dose_receipt_projection"] = {
                "state": "error",
                "error": type(exc).__name__,
            }
        body["details"] = details

    return JSONResponse(content=body, status_code=code)


@router.get("/health/db", include_in_schema=False, dependencies=[Depends(_require_internal_probe)])
def health_db():
    """Database health: connection test, pool statistics, query latency."""
    start = time.monotonic()
    try:
        db_info = _check_db()
        return {
            "status": "ok",
            "latency_ms": db_info["latency_ms"],
            "details": {
                "connection": "ok",
                "query_latency_ms": db_info["latency_ms"],
                "pool": db_info["pool"],
            },
        }
    except Exception as exc:
        return JSONResponse(
            content={
                "status": "error",
                "latency_ms": _ms_since(start),
                "details": {
                    "connection": "error",
                    "error": str(exc)[:200],
                },
            },
            status_code=503,
        )


@router.get(
    "/health/redis", include_in_schema=False, dependencies=[Depends(_require_internal_probe)]
)
def health_redis():
    """Redis health: ping, memory info, rate limiter mode."""
    start = time.monotonic()
    try:
        redis_info = _check_redis()
        ping_ok = redis_info.get("ping") in ("ok", "skipped")
        status = "ok" if ping_ok else "degraded"
        code = 200 if ping_ok else 503

        return JSONResponse(
            content={
                "status": status,
                "latency_ms": redis_info.get("latency_ms", _ms_since(start)),
                "details": redis_info,
            },
            status_code=code,
        )
    except Exception as exc:
        return JSONResponse(
            content={
                "status": "error",
                "latency_ms": _ms_since(start),
                "details": {"error": str(exc)[:200]},
            },
            status_code=503,
        )


@router.get("/health/llm", include_in_schema=False, dependencies=[Depends(_require_internal_probe)])
def health_llm():
    """LLM provider health: circuit breaker status for each provider."""
    start = time.monotonic()
    try:
        providers = _check_llm_providers()

        status = _aggregate_provider_status(providers)

        return {
            "status": status,
            "latency_ms": _ms_since(start),
            "details": {
                "providers": providers,
            },
        }
    except Exception as exc:
        return JSONResponse(
            content={
                "status": "error",
                "latency_ms": _ms_since(start),
                "details": {"error": str(exc)[:200]},
            },
            status_code=503,
        )

# This protected diagnostic is not the process restart/liveness probe.
def _background_task_running(attribute: str) -> Optional[bool]:
    """Read this serving process's task reference, without starting or awaiting work."""
    try:
        from app.features.plan_generation.jobs import worker
        task = getattr(worker, attribute)
        if task is None:
            return False  # Known not started in this process.
        done = task.done()
        return not done if type(done) is bool else None
    except Exception as exc:
        # Missing/unreadable instrumentation is unknown, never proof of liveness.
        # Do not expose exception details, task payloads or configuration secrets.
        logger.error('generation_background_task_observation_failed attribute=%s error_class=%s',
                     attribute,type(exc).__name__)
        return None


def _generation_observations():
    try:
        _check_db()
        database = True
    except Exception:
        database = False
    dispatcher = _background_task_running("_DISPATCHER_TASK")
    queue = None
    if database:
        try:
            from app.db.database import SessionLocal
            with SessionLocal() as db:
                # Readability of the actual runtime queue, including an empty one.
                # No patient/job identifiers or provider call are returned.
                db.execute(text("SELECT 1 FROM plan_generation_jobs LIMIT 1")).first()
            queue = True
        except Exception:
            queue = False
    return database, dispatcher, queue


@router.get("/health/generation", dependencies=[Depends(_require_internal_probe)])
def generation_readiness_probe():
    """Local configured prerequisites; never a paid or clinical-success probe."""
    from app.features.plan_generation.infrastructure.generation_readiness import (
        generation_configuration_readiness,
    )
    database, dispatcher, queue = _generation_observations()
    result = generation_configuration_readiness(
        db_available=database, worker_running=dispatcher, queue_responding=queue
    )
    result["dispatcher_observation"] = "local_task_active_only"
    result["dispatcher_running"] = dispatcher
    result["watchdog_running"] = _background_task_running("_SWEEP_TASK")
    result["background_task_observation"] = "serving_process_task_state"
    return JSONResponse(result, status_code=200 if result["generation_admission_ready"] else 503)
