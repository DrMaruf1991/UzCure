"""
Rate Limiting Configuration for UzCure API
============================================
SYS-08 FIX: Per-user rate limiting (was per-IP).

Problem: In hospital settings, multiple doctors share the same external IP (NAT).
10 plans/hour per IP meant 5 doctors could only generate 2 plans each.

Fix: Extract user_id from JWT in Authorization header (lightweight, no DB call).
Fall back to IP for unauthenticated endpoints (login, register, OTP).

Evidence: External audit flagged this as a scalability concern for clinical deployments.
"""

import logging
from slowapi import Limiter
from slowapi.util import get_remote_address  # noqa: F401 — kept for callers/tests

from app.core.client_ip import rate_limit_identity, resolve_client_ip
from starlette.requests import Request
import os
import ipaddress
import time
from typing import Union

logger = logging.getLogger(__name__)


def _rate_limit_enabled() -> bool:
    """Resolve whether SlowAPI endpoint-level limits are enabled."""
    explicit_enabled = os.getenv("RATE_LIMIT_ENABLED")
    if explicit_enabled is not None:
        return explicit_enabled.strip().lower() not in {"0", "false", "no", "off"}

    # Backward compatibility with existing env toggle.
    if os.getenv("DISABLE_RATE_LIMIT", "0") == "1":
        return False

    from app.core.deployment_class import real_deployment

    # S1: on by default on a real deployment; a declared local/test process runs without.
    return real_deployment()


def _load_bypass_networks() -> list[Union[ipaddress.IPv4Network, ipaddress.IPv6Network]]:
    raw = os.getenv("RATE_LIMIT_BYPASS_IPS", "")
    networks: list[Union[ipaddress.IPv4Network, ipaddress.IPv6Network]] = []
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


def _is_rate_limit_bypass_ip(ip: str) -> bool:
    if not ip:
        return False
    try:
        ip_obj = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for network in _load_bypass_networks():
        if ip_obj in network:
            return True
    return False


def _get_rate_limit_key(request: Request) -> str:
    """SYS-08 FIX: Per-user rate limiting with IP fallback.

    For authenticated endpoints: extracts user_id from JWT (no DB call).
    For unauthenticated endpoints: falls back to IP address.

    JWT decode is fast (~0.1ms) — acceptable overhead for rate limit check.
    """
    # resolve_client_ip, NOT get_remote_address. slowapi's helper returns the
    # transport peer, which behind Azure App Service is the platform front end —
    # it does not identify a caller, so no per-client bucket ever accumulated and
    # NOTHING was rate limited. Measured live 2026-07-26: 27 failed logins from
    # one client produced zero 429s against a 5/minute limit.
    ip = resolve_client_ip(request)
    if _is_rate_limit_bypass_ip(ip):
        return f"bypass:{ip}:{time.time_ns()}"

    # Delegated so the MIDDLEWARE limiter uses the identical identity. Keeping a
    # second copy here is how the SYS-08 NAT fix ended up in this limiter and not
    # the other one, which cost a clinic 43% of its requests.
    return rate_limit_identity(request)


def rate_limit_storage_uri() -> str:
    """The ONE storage decision, shared by both rate limiters in this app.

    Why this exists
    ---------------
    There are two independent rate limiters here:

      * this slowapi `limiter`, whose decorators guard 17 endpoints including
        login (5/min), OTP (3/min — SMS costs money) and AI plan generation,
      * `core.rate_middleware.RateLimiterManager`, the path-based middleware.

    Only the middleware's mode was ever reported. `/health.rate_limiter_mode`
    returns `_manager.mode`, so the moment `USE_REDIS_RATE_LIMIT=true` succeeds,
    health announces "redis" while every decorator above stays in per-process
    memory — because this Limiter was constructed with no `storage_uri` at all
    and therefore always used `limits`' in-memory default, regardless of config.

    A security control that is weaker than the system says it is, is worse than
    one that is honestly weak. Deriving both from this function means the two
    can no longer disagree, and `rate_limiter_condition()` can report the truth.
    """
    backend = os.getenv("RATE_LIMIT_BACKEND", "").strip().lower()

    # Postgres: shared counters with no new infrastructure. The database is
    # already the primary datastore, and the limits that genuinely need
    # cross-instance correctness (login, OTP, plan generation) are low-QPS.
    if backend in {"postgres", "postgresql"}:
        # Imported for the SIDE EFFECT of registering the postgresql:// scheme
        # with `limits`; without it storage_from_string raises ConfigurationError.
        from app.core import rate_limit_pg  # noqa: F401

        url = _rate_limit_database_url()
        if url:
            return url
        logger.error(
            "RATE_LIMIT_BACKEND=postgres but no usable DATABASE_URL; "
            "falling back to per-process in-memory rate limits"
        )
        return "memory://"

    if os.getenv("USE_REDIS_RATE_LIMIT", "false").lower() != "true":
        return "memory://"
    url = os.getenv("REDIS_URL", "").strip()
    # An operator asking for Redis without supplying one must not silently get
    # in-memory limits while believing they are shared.
    if not url:
        logger.error(
            "USE_REDIS_RATE_LIMIT=true but REDIS_URL is empty; "
            "falling back to per-process in-memory rate limits"
        )
        return "memory://"
    return url


def _rate_limit_database_url() -> str:
    """The DSN the counter table lives in.

    Defaults to the application database. RATE_LIMIT_DATABASE_URL exists so the
    counters can be relocated without a code change — but the counters must be
    visible to EVERY instance, so pointing it at a per-instance database would
    silently restore per-process limits while still reporting "shared".
    """
    explicit = os.getenv("RATE_LIMIT_DATABASE_URL", "").strip()
    return explicit or os.getenv("DATABASE_URL", "").strip()


def rate_limit_backend() -> str:
    """ "memory" | "redis" | "postgres" — where the decorator limits count."""
    uri = rate_limit_storage_uri()
    if uri.startswith(("postgresql", "postgres")):
        return "postgres"
    if uri.startswith(("redis", "rediss", "valkey")):
        return "redis"
    return "memory"


def rate_limit_enforcement_scope() -> str:
    """ "shared" if limits are enforced across all instances, else "per_process".

    In-memory counters live in one worker process. With N app instances the
    effective limit is N x the configured one: "5 login attempts per minute"
    becomes 5N, and the brute-force protection quietly weakens in proportion to
    how successful the product is. Nothing in the system said this out loud.
    """
    return "per_process" if rate_limit_backend() == "memory" else "shared"


# Initialize limiter with per-user rate limiting. `storage_uri` is explicit:
# omitting it silently pinned every decorator limit to per-process memory.
limiter = Limiter(
    key_func=_get_rate_limit_key,
    enabled=_rate_limit_enabled(),
    storage_uri=rate_limit_storage_uri(),
)

# === RATE LIMIT DEFINITIONS ===
# Format: "X per Y" where Y = second, minute, hour, day

# Authentication - strict limits to prevent brute force (always IP-based — no JWT yet)
AUTH_LOGIN_LIMIT = "5 per minute"
AUTH_OTP_LIMIT = "3 per minute"  # SMS costs money!
AUTH_REGISTER_LIMIT = "10 per hour"
AUTH_REFRESH_LIMIT = "30 per minute"

# AI/Claude API - expensive operations (now per-user, not per-IP)
# AI_GENERATE_PLAN_LIMIT / AI_CASE_HISTORY_LIMIT REMOVED, 2026-09-02.
#
# "10 per hour" throttled the clinician, not an attacker. A doctor working
# through a morning clinic legitimately generates for many patients, and a
# complex case that fails or is held is legitimately re-run after the missing
# detail is supplied -- so the ceiling bit exactly the people it was never aimed
# at, and produced a 429 that reads as a product fault.
#
# Cost and load are bounded where they actually arise, and by mechanisms that do
# not stop clinical work:
#   * PLAN_GENERATION_MAX_INFLIGHT bounds concurrent generations per process;
#     excess stays queued in Postgres rather than being refused;
#   * server-enforced idempotency on the request hash collapses a double click
#     or a client retry into one billed generation;
#   * FailureCooldownGuard blocks a retry storm for 90s after a FAILURE, which
#     is the case a limit should actually catch.
#
# The constants are deleted rather than left unused so no future route can
# re-apply them by autocomplete. `test_a_doctor_is_never_throttled_out_of_
# generating.py` fails if they return.
AI_FEEDBACK_LIMIT = "30 per hour"

# Scheduler - prevent abuse
SCHEDULER_LIMIT = "5 per minute"

# Write operations
WRITE_LIMIT = "30 per minute"
BULK_WRITE_LIMIT = "10 per minute"

# Read operations - more generous
READ_LIMIT = "100 per minute"
LIST_LIMIT = "60 per minute"

# General fallback
DEFAULT_LIMIT = "100 per minute"

# Admin operations
ADMIN_LIMIT = "30 per minute"
