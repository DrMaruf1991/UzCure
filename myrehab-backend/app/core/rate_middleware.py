"""
Rate Limiting Middleware - Production-Ready with Redis Support
==============================================================
Supports both in-memory (development) and Redis (production) backends.

SEC-002 FIX: Added failsafe for when Redis is unavailable.
- When Redis goes down, falls back to in-memory rate limiting with LOWER limits
  (50 req/min vs 100 req/min -- more conservative when degraded)
- Periodic reconnection attempts every 30 seconds
- rate_limiter_mode exposed for health checks: "redis" | "memory" | "disabled"
- WARNING logged on every mode transition
"""

import asyncio
import ipaddress
import logging
import os
import re
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Literal, Optional, Tuple, Union

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp

from app.core.client_ip import rate_limit_identity, resolve_client_ip

logger = logging.getLogger(__name__)

# Try to import redis, fall back to in-memory if not available
try:
    import redis

    REDIS_AVAILABLE = True
except ImportError:
    REDIS_AVAILABLE = False
    logger.warning(
        "Redis not installed. Using in-memory rate limiting (not suitable for production)."
    )


# Liveness endpoints must never be rate-limited: a request flood (e.g. a
# credential scanner) would otherwise 429 the orchestrator's health probes and
# flap the service unhealthy. /health/live is App Service's probe (P2-T13); with
# RATE_LIMIT_BACKEND=postgres every limited request is a database round trip, so
# an unexempted probe would tie liveness to the database after all.
#
# `/api/auth/session-context` is also intentionally exempt. It is a read-only
# auth-state probe used by every React route boundary to decide whether to show
# signed-out, forbidden, or role-specific content. Throttling that endpoint under
# a signed-out route sweep converts a correct unauthenticated state into a
# browser-level CORS-looking failure before React can render the safe fallback.
# Brute-force-sensitive endpoints such as login, OTP, password reset, and
# workspace-access keep their dedicated limits.
_RATE_LIMIT_EXEMPT_PATHS = frozenset(
    {"/health", "/health/live", "/metrics", "/api/auth/session-context"}
)


def _rate_limit_disabled() -> bool:
    """Disable rate limiting for a declared local/test process or via env toggles."""

    # New explicit toggle: RATE_LIMIT_ENABLED=false disables rate limiting.
    # Empty string is treated as unset so it does not override env-based detection.
    explicit_enabled = os.getenv("RATE_LIMIT_ENABLED")
    if explicit_enabled is not None and explicit_enabled.strip():
        return explicit_enabled.strip().lower() in {"0", "false", "no", "off"}

    # Explicitly disable via env var
    if os.getenv("DISABLE_RATE_LIMIT", "0") == "1":
        return True
    from app.core.deployment_class import real_deployment

    return not real_deployment()


# Backward compatibility alias
_rate_limit_disabled_for_tests = _rate_limit_disabled


def _load_bypass_networks() -> List[Union[ipaddress.IPv4Network, ipaddress.IPv6Network]]:
    """
    Parse RATE_LIMIT_BYPASS_IPS env var.
    Supports comma-separated IPs or CIDR ranges.
    """
    raw = os.getenv("RATE_LIMIT_BYPASS_IPS", "")
    networks: List[Union[ipaddress.IPv4Network, ipaddress.IPv6Network]] = []
    if not raw:
        return networks

    for item in raw.split(","):
        value = item.strip()
        if not value:
            continue
        try:
            if "/" in value:
                networks.append(ipaddress.ip_network(value, strict=False))
            else:
                ip_obj = ipaddress.ip_address(value)
                prefix = 32 if ip_obj.version == 4 else 128
                networks.append(ipaddress.ip_network(f"{value}/{prefix}", strict=False))
        except ValueError:
            logger.warning("Invalid RATE_LIMIT_BYPASS_IPS entry ignored: %s", value)
    return networks


def _is_rate_limit_bypass_ip(client_ip: str) -> bool:
    """Check whether client IP is in configured bypass list."""
    if not client_ip:
        return False
    try:
        ip_obj = ipaddress.ip_address(client_ip)
    except ValueError:
        return False

    for net in _load_bypass_networks():
        if ip_obj in net:
            return True
    return False


class RedisRateLimiter:
    """Redis-based rate limiter for production use."""

    def __init__(self, redis_url: Optional[str] = None) -> None:
        from app.core.config import settings

        self.redis_url: str = redis_url or settings.build_redis_url()
        self._client: Optional["redis.Redis[str]"] = None

    @property
    def client(self) -> Optional["redis.Redis[str]"]:
        if self._client is None:
            try:
                self._client = redis.from_url(self.redis_url, decode_responses=True)
                self._client.ping()  # Test connection
                logger.info("Redis connected for rate limiting")
            except Exception as e:
                logger.error("Redis connection failed: %s", e)
                self._client = None
        return self._client

    def is_connected(self) -> bool:
        try:
            return self.client is not None and self.client.ping()
        except Exception:
            self._client = None
            return False

    def check_rate_limit(self, key: str, limit: int, window_seconds: int) -> Tuple[bool, int]:
        """
        Check if request is within rate limit.
        Returns (is_allowed, current_count).
        Raises ConnectionError if Redis is unavailable (caller must handle).
        """
        client = self.client
        if not client:
            raise ConnectionError("Redis client unavailable")

        try:
            pipe = client.pipeline()
            now = datetime.now(timezone.utc).timestamp()
            window_start = now - window_seconds

            # Remove old entries
            pipe.zremrangebyscore(key, 0, window_start)
            # Add current request
            pipe.zadd(key, {str(now): now})
            # Count requests in window
            pipe.zcard(key)
            # Set expiry
            pipe.expire(key, window_seconds + 1)

            results = pipe.execute()
            count: int = results[2]

            return count <= limit, count
        except Exception as e:
            # Reset client so next call re-creates connection
            self._client = None
            raise ConnectionError(f"Redis rate limit error: {e}") from e

    def block_ip(self, ip: str, duration_seconds: int) -> None:
        """Block an IP for specified duration."""
        if not self.client:
            raise ConnectionError("Redis client unavailable for IP blocking")
        try:
            key = f"blocked:{ip}"
            self.client.setex(key, duration_seconds, "1")
        except Exception as e:
            self._client = None
            raise ConnectionError(f"Redis block error: {e}") from e

    def is_blocked(self, ip: str) -> bool:
        """Check if IP is blocked."""
        if not self.client:
            raise ConnectionError("Redis client unavailable for block check")
        try:
            return self.client.exists(f"blocked:{ip}") > 0
        except Exception as e:
            self._client = None
            raise ConnectionError(f"Redis block check error: {e}") from e


class InMemoryRateLimiter:
    """
    In-memory rate limiter for development or as failsafe when Redis is down.

    SEC-002: When used as a Redis failsafe, this limiter uses a LOWER limit
    than Redis (50 req/min vs 100 req/min) -- more conservative when degraded.
    """

    # Failsafe limits are lower than Redis limits (conservative)
    FAILSAFE_RATE_LIMIT: int = 50  # requests per minute (vs 100 for Redis)
    FAILSAFE_BURST_LIMIT: int = 10  # requests per second (vs 20 for Redis)

    def __init__(self) -> None:
        self.request_counts: Dict[str, List[datetime]] = defaultdict(list)
        self.blocked_ips: Dict[str, datetime] = {}
        self.lock: asyncio.Lock = asyncio.Lock()
        self._check_call_count: int = 0

    async def check_rate_limit(self, key: str, limit: int, window_seconds: int) -> Tuple[bool, int]:
        self._check_call_count += 1
        if self._check_call_count >= 1000:
            self._check_call_count = 0
            self.cleanup()
        async with self.lock:
            now = datetime.now(timezone.utc)
            window_start = now - timedelta(seconds=window_seconds)

            self.request_counts[key] = [ts for ts in self.request_counts[key] if ts > window_start]

            count = len(self.request_counts[key])
            if count >= limit:
                return False, count

            self.request_counts[key].append(now)
            return True, count + 1

    async def block_ip(self, ip: str, duration_seconds: int) -> None:
        async with self.lock:
            self.blocked_ips[ip] = datetime.now(timezone.utc) + timedelta(seconds=duration_seconds)

    async def is_blocked(self, ip: str) -> bool:
        async with self.lock:
            if ip in self.blocked_ips:
                if self.blocked_ips[ip] > datetime.now(timezone.utc):
                    return True
                del self.blocked_ips[ip]
            return False

    def cleanup(self) -> None:
        """Remove stale entries to prevent memory growth."""
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(minutes=5)
        stale_keys = [
            k
            for k, timestamps in self.request_counts.items()
            if not timestamps or timestamps[-1] < cutoff
        ]
        for k in stale_keys:
            del self.request_counts[k]

        expired_ips = [ip for ip, expiry in self.blocked_ips.items() if expiry <= now]
        for ip in expired_ips:
            del self.blocked_ips[ip]


# =============================================================================
# SEC-002: Rate Limiter Manager with Redis failsafe
# =============================================================================

RateLimiterMode = Literal["redis", "postgres", "memory", "disabled"]


class RateLimiterManager:
    """
    Manages rate limiter state with automatic Redis failover.

    When Redis becomes unavailable:
    1. Falls back to in-memory rate limiting with LOWER limits
    2. Logs a WARNING on every mode transition
    3. Periodically attempts to reconnect to Redis (every 30 seconds)
    4. Exposes current mode for health checks
    """

    INITIAL_RECONNECT_DELAY_SECONDS: float = 1.0
    MAX_RECONNECT_DELAY_SECONDS: float = 30.0

    def __init__(self) -> None:
        self._redis_limiter: Optional[RedisRateLimiter] = None
        self._memory_limiter: InMemoryRateLimiter = InMemoryRateLimiter()
        self._mode: RateLimiterMode = "disabled"
        self._initialization_error_type: Optional[str] = None
        self._last_redis_check: float = 0.0
        self._next_reconnect_delay_seconds: float = self.INITIAL_RECONNECT_DELAY_SECONDS
        self._lock: threading.Lock = threading.Lock()
        self._redis_enabled: bool = (
            os.getenv("USE_REDIS_RATE_LIMIT", "false").lower() == "true" and REDIS_AVAILABLE
        )
        # Shared Postgres counters. Built lazily and ONLY when the decorator
        # limiter is also on Postgres: the two limiters must never disagree
        # about whether limits are shared, which is the split-brain state
        # `rate_limiter_condition()` reports as a defect.
        self._pg_limiter: Optional[Any] = None

    @property
    def mode(self) -> RateLimiterMode:
        """Current rate limiter mode for health checks."""
        if _rate_limit_disabled():
            return "disabled"
        # Health requests are exempt from consuming counters, so they may be
        # the first requests this worker serves. Resolve the same backend an
        # ordinary request uses before reporting its authority. Do not replace
        # an already established fallback or mismatched mode here.
        if self._mode == "disabled":
            try:
                self.get_limiter()
            except Exception as exc:
                error_type = type(exc).__name__
                if self._initialization_error_type != error_type:
                    logger.warning("rate_limiter_initialization_failed error_type=%s", error_type)
                self._initialization_error_type = error_type
                return self._mode
        self._initialization_error_type = None
        return self._mode

    def _try_redis_reconnect(self) -> bool:
        """
        Attempt Redis reconnection if enough time has passed since last attempt.
        Returns True if Redis is now available.
        """
        now = time.monotonic()
        if now - self._last_redis_check < self._next_reconnect_delay_seconds:
            return False

        with self._lock:
            # Double-check after acquiring lock
            if time.monotonic() - self._last_redis_check < self._next_reconnect_delay_seconds:
                return False

            self._last_redis_check = time.monotonic()

            if self._redis_limiter is None:
                self._redis_limiter = RedisRateLimiter()

            try:
                if self._redis_limiter.is_connected():
                    self._next_reconnect_delay_seconds = self.INITIAL_RECONNECT_DELAY_SECONDS
                    if self._mode != "redis":
                        logger.warning(
                            "Rate limiter reconnected to Redis. Switching from '%s' to 'redis' mode.",
                            self._mode,
                        )
                        self._mode = "redis"
                    return True
            except Exception as e:
                logger.debug("Redis reconnection attempt failed: %s", e)

            self._next_reconnect_delay_seconds = min(
                self._next_reconnect_delay_seconds * 2,
                self.MAX_RECONNECT_DELAY_SECONDS,
            )
            return False

    def _postgres_limiter(self) -> Optional[Any]:
        """The shared-counter limiter, or None when this app is not using one.

        Tied to the DECORATOR limiter's backend on purpose. Selecting shared
        storage for one limiter and not the other is the split-brain state that
        made `/health.rate_limiter_mode` a lie in the first place; making both
        read the same decision means the two cannot drift apart.
        """
        from app.core.rate_limit import rate_limit_backend

        if rate_limit_backend() != "postgres":
            # Drop a stale instance if configuration changed back.
            self._pg_limiter = None
            return None
        if self._pg_limiter is None:
            from limits.storage import storage_from_string

            from app.core.rate_limit import rate_limit_storage_uri
            from app.core.rate_limit_pg import PostgresBackedLimiter

            self._pg_limiter = PostgresBackedLimiter(storage_from_string(rate_limit_storage_uri()))
        return self._pg_limiter

    def get_limiter(self) -> Tuple[Union[RedisRateLimiter, InMemoryRateLimiter], RateLimiterMode]:
        """
        Get the appropriate rate limiter.
        Returns (limiter_instance, current_mode).
        """
        pg = self._postgres_limiter()
        if pg is not None:
            self._mode = "postgres"
            return pg, "postgres"

        if not self._redis_enabled:
            self._mode = "memory"
            return self._memory_limiter, "memory"

        # If currently on Redis, verify connection is still alive
        if self._mode == "redis" and self._redis_limiter is not None:
            return self._redis_limiter, "redis"

        # Try to connect/reconnect to Redis
        if self._try_redis_reconnect():
            assert self._redis_limiter is not None
            return self._redis_limiter, "redis"

        # Fall back to memory
        if self._mode != "memory":
            logger.warning(
                "Rate limiter falling back to in-memory mode",
                extra={"reason": "Redis unavailable", "previous_mode": self._mode},
            )
            self._mode = "memory"

        return self._memory_limiter, "memory"

    def handle_redis_failure(self, error: Exception) -> None:
        """Called when a Redis operation fails. Triggers fallback to memory."""
        if self._mode != "memory":
            logger.warning(
                "Rate limiter falling back to in-memory mode",
                extra={"reason": str(error)},
            )
            self._mode = "memory"
            # Start reconnection attempts with short delay, then back off on failures.
            self._next_reconnect_delay_seconds = self.INITIAL_RECONNECT_DELAY_SECONDS
            self._last_redis_check = time.monotonic()


# Global singleton
_manager = RateLimiterManager()


def get_rate_limiter_mode() -> RateLimiterMode:
    """
    Get the current rate limiter mode for health check endpoints.

    Returns:
        "redis"    - Using Redis-backed rate limiting (production)
        "memory"   - Using in-memory fallback (degraded, lower limits)
        "disabled" - Rate limiting is disabled (test/dev environment)
    """
    return _manager.mode


def rate_limiter_condition() -> dict:
    """The self-declared condition of ALL rate limiting in this process.

    `get_rate_limiter_mode()` describes only the middleware. It was the single
    value exposed at `/health.rate_limiter_mode`, which made it read as a
    statement about rate limiting in general — it never was. The slowapi
    decorator limiter (login, OTP, AI plan generation, 17 endpoints) is a
    separate limiter with separate storage, and it was constructed with no
    storage_uri at all, so it stayed in per-process memory no matter what
    `USE_REDIS_RATE_LIMIT` said. Enabling Redis would have flipped health to
    "redis" while every one of those limits remained per-process.

    `effective` is deliberately the WEAKEST of the two, never the best-looking:
    a system is only as protected as its weakest limiter, and a green reading
    that hides a degraded component is how this stayed invisible.

    `enforcement_scope` names the property that actually matters operationally.
    In-memory counters are per worker process, so with N instances the real
    limit is N x the configured one — "5 login attempts per minute" becomes 5N.
    This app runs at 1 instance today (verified 2026-07-26: numberOfWorkers=1,
    no autoscale rules), which is the ONLY reason per-process counters are
    currently correct. Scaling out silently weakens every limit, so the
    condition is stated on every health check rather than assumed.
    """
    from app.core.rate_limit import rate_limit_backend, rate_limit_enforcement_scope

    middleware_mode = _manager.mode
    decorator_mode = rate_limit_backend()
    decorator_shared = decorator_mode != "memory"
    middleware_shared = middleware_mode in {"redis", "postgres"}

    if middleware_mode == "disabled":
        effective = "disabled"
    elif middleware_shared and decorator_shared:
        # Both shared. Name the weaker-sounding of the two only when they differ,
        # so the value is never more reassuring than reality.
        effective = middleware_mode if middleware_mode == decorator_mode else "mixed_shared"
    else:
        effective = "memory"

    report: dict = {
        "effective": effective,
        "middleware": middleware_mode,
        "decorators": decorator_mode,
        "enforcement_scope": rate_limit_enforcement_scope(),
        # SYMMETRIC. The first version only caught redis-middleware +
        # memory-decorators, so moving the decorators to shared storage while
        # the middleware stayed in memory would have read as healthy — the same
        # blind spot, mirrored.
        "split_brain": middleware_shared != decorator_shared,
    }
    if getattr(_manager, "_initialization_error_type", None):
        report["initialization_error_type"] = _manager._initialization_error_type

    # How many app instances are actually live. This is the number that decides
    # whether per-process counters are correct, and it was previously nowhere:
    # "5 login attempts per minute" is 5N with N instances, and nothing measured
    # N. Counted from the shared table regardless of which backend is selected,
    # so the answer exists BEFORE anyone remembers to switch backends.
    observed = _observed_instances()
    if observed:
        report["observed_instances"] = observed
        # THE ASSERTION. Per-process limits are correct at exactly one instance
        # and silently wrong above it. Detected, not remembered.
        report["under_enforced"] = observed > 1 and report["enforcement_scope"] == "per_process"
    else:
        report["under_enforced"] = False

    # A shared store that is failing open still enforces nothing. Surface it, or
    # "shared" reads as protection that is not actually being applied.
    if decorator_shared:
        try:
            from limits.storage import storage_from_string

            from app.core.rate_limit import rate_limit_storage_uri

            storage_options = (
                {"socket_connect_timeout": 1, "socket_timeout": 1}
                if decorator_mode == "redis"
                else {}
            )
            store = storage_from_string(rate_limit_storage_uri(), **storage_options)
            healthy = bool(store.check())
            cond = getattr(store, "condition", None)
            details = cond() if callable(cond) else {}
            report["store"] = {
                "backend": details.get("backend", decorator_mode),
                "healthy": healthy and not bool(details.get("degraded", False)),
            }
        except Exception as exc:  # noqa: BLE001 — health must never raise
            report["store"] = {
                "backend": decorator_mode,
                "healthy": False,
                "error_type": type(exc).__name__,
            }

    return report


def _observed_instances() -> int:
    """Live instance count from the shared counters table; 0 when unavailable.

    Deliberately best-effort and throttled to one write per process per minute.
    Health must never raise, and this must never become a per-request cost.
    """
    try:
        from app.core.rate_limit import _rate_limit_database_url
        from app.core.rate_limit_pg import (
            PostgresRateLimitStorage,
            count_live_instances,
            heartbeat_instance,
        )

        dsn = _rate_limit_database_url()
        if not dsn or dsn.lower().startswith("sqlite"):
            return 0
        global _instance_probe
        if _instance_probe is None:
            _instance_probe = PostgresRateLimitStorage(dsn)
        heartbeat_instance(_instance_probe)
        return count_live_instances(_instance_probe)
    except Exception:  # noqa: BLE001 — never let observability break health
        logger.debug("instance_count_unavailable", exc_info=True)
        return 0


_instance_probe: Any = None

# Only the canonical read endpoint belongs to this traffic class. Mutations,
# malformed IDs, subresources and unauthenticated requests retain the ordinary
# budget. Full authentication and ownership checks still run in the endpoint.
_PLAN_STATUS_PATH = re.compile(
    r"/api/plans/jobs/(?:[0-9a-fA-F]{32}|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
)


# Backward-compatible function
def get_limiter() -> Union[RedisRateLimiter, InMemoryRateLimiter]:
    """Get appropriate rate limiter based on environment."""
    limiter, _ = _manager.get_limiter()
    return limiter


class RateLimitMiddleware(BaseHTTPMiddleware):
    """
    Global rate limiting middleware.
    Uses Redis in production, in-memory for development.

    SEC-002: When Redis fails, automatically falls back to in-memory
    with a LOWER rate limit (50 req/min instead of 100 req/min).
    """

    def __init__(self, app: ASGIApp, requests_per_minute: int = 100) -> None:
        super().__init__(app)
        self.requests_per_minute = requests_per_minute
        # Failsafe limit is lower than normal (conservative when degraded)
        self.failsafe_requests_per_minute = InMemoryRateLimiter.FAILSAFE_RATE_LIMIT
        # Four independent episode observers at the server's 2-second cadence
        # require 120 reads/minute before the Doctor does any other work. The
        # former shared 100/min bucket shut all four down while jobs continued.
        # Six observers fit this finite default; more receive backpressure.
        # This is one shared per-user bucket, never multiplied by job/session.
        self.plan_status_requests_per_minute = int(
            os.getenv("PLAN_STATUS_REQUESTS_PER_MINUTE", "180")
        )
        if self.plan_status_requests_per_minute < 1:
            raise ValueError("PLAN_STATUS_REQUESTS_PER_MINUTE must be a positive integer")

    async def dispatch(self, request: Request, call_next):  # type: ignore[override]
        if _rate_limit_disabled_for_tests():
            return await call_next(request)

        if request.url.path in _RATE_LIMIT_EXEMPT_PATHS:
            return await call_next(request)

        # See app/core/client_ip.py: request.client.host is the Azure front end, not
        # the caller, so it cannot key a per-client limit.
        client_ip = resolve_client_ip(request)
        # Burst protection counts and BLOCKS per identity, not per IP. Blocking an
        # IP for 300s in a NAT'd clinic means one clinician clicking quickly locks
        # out every colleague for five minutes — a self-inflicted clinic outage.
        # Unauthenticated callers still collapse to their IP, which is correct:
        # that is where floods and brute force come from.
        identity = rate_limit_identity(request)
        if _is_rate_limit_bypass_ip(client_ip):
            return await call_next(request)

        limiter, current_mode = _manager.get_limiter()
        # Per-IDENTITY, not per-IP. A clinic behind one NAT shared this bucket:
        # measured 43% x 429 with 10 clinicians at 4 req/s. Unauthenticated
        # callers still key on IP, which is where brute force lives.
        status_read = (
            request.method == "GET"
            and identity.startswith("user:")
            and _PLAN_STATUS_PATH.fullmatch(request.url.path) is not None
        )
        key = f"rate:plan-status:{identity}" if status_read else f"rate:{identity}"

        # Determine limit based on mode
        effective_limit = (
            (self.plan_status_requests_per_minute if status_read else self.requests_per_minute)
            if current_mode in ("redis", "postgres")
            else self.failsafe_requests_per_minute
        )

        # Check rate limit
        if isinstance(limiter, RedisRateLimiter):
            try:
                is_allowed, count = limiter.check_rate_limit(key, effective_limit, 60)
            except ConnectionError as e:
                _manager.handle_redis_failure(e)
                # Retry with in-memory fallback
                is_allowed, count = await _manager._memory_limiter.check_rate_limit(
                    key, self.failsafe_requests_per_minute, 60
                )
        else:
            is_allowed, count = await limiter.check_rate_limit(key, effective_limit, 60)

        if not is_allowed:
            return JSONResponse(
                status_code=429,
                headers={"Retry-After": "60"},
                content={
                    "success": False,
                    "error": {
                        "code": "RATE_LIMITED",
                        "message": "Rate limit exceeded. Please slow down.",
                        "details": [],
                        "request_id": getattr(getattr(request, "state", None), "request_id", ""),
                    },
                    "retry_after_seconds": 60,
                },
            )

        response = await call_next(request)
        return response


def burst_refusal(identity: str, *, request_id: str, just_blocked: bool, block_seconds: int) -> JSONResponse:
    """The ONE 429 body of burst protection, naming WHO is blocked.

    Burst protection keys on rate_limit_identity(): ``user:<id>`` for a signed-in
    caller, the client IP only for anonymous traffic. The six hand-written copies
    this replaces all said "IP ... blocked", so a blocked ACCOUNT was reported as a
    blocked address (measured on preview 2026-10-08: the patient account was blocked
    while sign-in from the same IP succeeded).
    """
    who = "This account" if identity.startswith("user:") else "This address"
    if just_blocked:
        message = f"Too many requests in one second. {who} is blocked for {block_seconds} seconds."
    else:
        message = f"{who} is temporarily blocked after too many requests in one second."
    return JSONResponse(
        status_code=429,
        content={
            "success": False,
            "error": {"code": "RATE_LIMITED", "message": message, "details": [], "request_id": request_id},
            "retry_after_seconds": block_seconds,
        },
    )


class BurstProtectionMiddleware(BaseHTTPMiddleware):
    """
    Burst protection - blocks IPs making too many requests in short time.

    SEC-002: When Redis fails, falls back to in-memory with a lower burst limit.
    """

    def __init__(self, app: ASGIApp, requests_per_second: int = 20) -> None:
        super().__init__(app)
        self.requests_per_second = requests_per_second
        self.failsafe_requests_per_second = InMemoryRateLimiter.FAILSAFE_BURST_LIMIT

    async def dispatch(self, request: Request, call_next):  # type: ignore[override]
        if _rate_limit_disabled_for_tests():
            return await call_next(request)

        if request.url.path in _RATE_LIMIT_EXEMPT_PATHS:
            return await call_next(request)

        # See app/core/client_ip.py: request.client.host is the Azure front end, not
        # the caller, so it cannot key a per-client limit.
        client_ip = resolve_client_ip(request)
        # Burst protection counts and BLOCKS per identity, not per IP. Blocking an
        # IP for 300s in a NAT'd clinic means one clinician clicking quickly locks
        # out every colleague for five minutes — a self-inflicted clinic outage.
        # Unauthenticated callers still collapse to their IP, which is correct:
        # that is where floods and brute force come from.
        burst_identity = rate_limit_identity(request)
        if _is_rate_limit_bypass_ip(client_ip):
            return await call_next(request)

        limiter, current_mode = _manager.get_limiter()

        effective_burst_limit = (
            self.requests_per_second
            if current_mode in ("redis", "postgres")
            else self.failsafe_requests_per_second
        )

        # Check if blocked + check burst limit
        if isinstance(limiter, RedisRateLimiter):
            try:
                if limiter.is_blocked(burst_identity):
                    return burst_refusal(
                        burst_identity,
                        request_id=getattr(getattr(request, "state", None), "request_id", ""),
                        just_blocked=False,
                        block_seconds=300,
                    )

                is_allowed, count = limiter.check_rate_limit(
                    f"burst:{burst_identity}",
                    effective_burst_limit,
                    1,
                )

                if not is_allowed:
                    limiter.block_ip(burst_identity, 300)  # Block for 5 minutes
                    return burst_refusal(
                        burst_identity,
                        request_id=getattr(getattr(request, "state", None), "request_id", ""),
                        just_blocked=True,
                        block_seconds=300,
                    )
            except ConnectionError as e:
                _manager.handle_redis_failure(e)
                # Fall through to in-memory path below
                limiter = _manager._memory_limiter
                effective_burst_limit = self.failsafe_requests_per_second
                # Re-check with in-memory
                if await limiter.is_blocked(burst_identity):
                    return burst_refusal(
                        burst_identity,
                        request_id=getattr(getattr(request, "state", None), "request_id", ""),
                        just_blocked=False,
                        block_seconds=300,
                    )
                is_allowed, count = await limiter.check_rate_limit(
                    f"burst:{burst_identity}",
                    effective_burst_limit,
                    1,
                )
                if not is_allowed:
                    await limiter.block_ip(burst_identity, 300)
                    return burst_refusal(
                        burst_identity,
                        request_id=getattr(getattr(request, "state", None), "request_id", ""),
                        just_blocked=True,
                        block_seconds=300,
                    )
        else:
            # In-memory path
            if await limiter.is_blocked(burst_identity):
                return burst_refusal(
                    burst_identity,
                    request_id=getattr(getattr(request, "state", None), "request_id", ""),
                    just_blocked=False,
                    block_seconds=300,
                )

            is_allowed, count = await limiter.check_rate_limit(
                f"burst:{burst_identity}",
                effective_burst_limit,
                1,
            )

            if not is_allowed:
                await limiter.block_ip(burst_identity, 300)
                return burst_refusal(
                    burst_identity,
                    request_id=getattr(getattr(request, "state", None), "request_id", ""),
                    just_blocked=True,
                    block_seconds=300,
                )

        response = await call_next(request)
        return response
