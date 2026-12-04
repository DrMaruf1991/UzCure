"""
Redis-Persistent Circuit Breaker for LLM Providers
====================================================
AI-001: Circuit breaker state survives server restarts by storing in Redis.

Design:
  - Redis key pattern: "cb:{provider_name}" -> JSON state
  - TTL: 600 seconds (10 min auto-reset)
  - Fallback: in-memory dict when Redis is unavailable
  - Thread-safe: uses Redis atomics; in-memory uses threading.Lock

State machine:
  CLOSED  -> OPEN       (failures >= threshold)
  OPEN    -> HALF_OPEN  (cooldown expired, allow 1 test request)
  HALF_OPEN -> CLOSED   (test request succeeds)
  HALF_OPEN -> OPEN     (test request fails)

ONE PROBE (DPB-10). HALF_OPEN admits exactly one caller: the probe claims a
lease atomically (Redis SET NX EX; in-memory under the lock) and every other
caller sees the circuit open until the probe's outcome releases the lease. A
probe that never reports frees the lease after `cooldown_seconds`. Before this,
`is_open` returned False to every caller while half_open, so the whole backlog
reached a provider that had just been failing.
"""

import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Literal, Optional

logger = logging.getLogger(__name__)

# Redis key prefix for circuit breaker state
CB_REDIS_PREFIX = "cb:"
# TTL in seconds -- state auto-resets after this period
CB_REDIS_TTL = 600

CircuitState = Literal["closed", "open", "half_open"]


@dataclass
class CircuitBreakerState:
    """Serializable circuit breaker state."""

    failures: int = 0
    state: CircuitState = "closed"
    last_failure: Optional[str] = None  # ISO8601 timestamp
    opened_at: Optional[str] = None  # ISO8601 when circuit opened

    def to_dict(self) -> Dict[str, Any]:
        return {
            "failures": self.failures,
            "state": self.state,
            "last_failure": self.last_failure,
            "opened_at": self.opened_at,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CircuitBreakerState":
        return cls(
            failures=int(data.get("failures", 0)),
            state=data.get("state", "closed"),
            last_failure=data.get("last_failure"),
            opened_at=data.get("opened_at"),
        )


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class RedisCircuitBreaker:
    """
    Per-provider circuit breaker with Redis persistence.

    Falls back to in-memory state when Redis is unavailable.
    The fallback is transparent -- callers never see Redis errors.
    """

    def __init__(
        self,
        provider_name: str,
        threshold: int = 3,
        cooldown_seconds: int = 120,
        redis_client: Optional[Any] = None,
    ) -> None:
        self.provider_name = provider_name
        self.threshold = threshold
        self.cooldown_seconds = cooldown_seconds
        self._redis = redis_client
        # In-memory fallback state (used when Redis is down)
        self._mem_state = CircuitBreakerState()
        self._lock = threading.Lock()
        self._using_redis = False
        # In-memory probe lease (monotonic deadline); Redis uses `_probe_key`.
        self._probe_until = 0.0

    @property
    def _redis_key(self) -> str:
        return f"{CB_REDIS_PREFIX}{self.provider_name}"

    @property
    def _probe_key(self) -> str:
        return f"{CB_REDIS_PREFIX}{self.provider_name}:probe"

    def _claim_probe(self) -> bool:
        """Atomically claim the single HALF_OPEN probe. True for one caller."""
        ttl = max(1, int(self.cooldown_seconds))
        if self._redis is not None:
            try:
                return bool(self._redis.set(self._probe_key, "1", nx=True, ex=ttl))
            except Exception as exc:  # noqa: BLE001 - fall back to the in-memory lease
                logger.warning(
                    "[CircuitBreaker:%s] Redis probe claim failed, using in-memory: %s",
                    self.provider_name,
                    str(exc)[:120],
                )
        with self._lock:
            now = time.monotonic()
            if self._probe_until > now:
                return False
            self._probe_until = now + ttl
            return True

    def _release_probe(self) -> None:
        if self._redis is not None:
            try:
                self._redis.delete(self._probe_key)
            except Exception:  # noqa: BLE001 - the lease expires on its own
                pass
        with self._lock:
            self._probe_until = 0.0

    def set_redis_client(self, client: Any) -> None:
        """Update the Redis client (e.g., after reconnection)."""
        self._redis = client

    # ------------------------------------------------------------------
    # Redis I/O helpers -- never raise, always fall back
    # ------------------------------------------------------------------

    def _load_from_redis(self) -> Optional[CircuitBreakerState]:
        """Load state from Redis. Returns None if Redis unavailable."""
        if self._redis is None:
            return None
        try:
            raw = self._redis.get(self._redis_key)
            if raw is None:
                # No state in Redis -- provider is clean (closed)
                self._using_redis = True
                return CircuitBreakerState()
            data = json.loads(raw)
            self._using_redis = True
            return CircuitBreakerState.from_dict(data)
        except Exception as exc:
            if self._using_redis:
                logger.warning(
                    "[CircuitBreaker:%s] Redis read failed, falling back to in-memory: %s",
                    self.provider_name,
                    str(exc)[:120],
                )
                self._using_redis = False
            return None

    def _save_to_redis(self, state: CircuitBreakerState) -> bool:
        """Save state to Redis with TTL. Returns False if Redis unavailable."""
        if self._redis is None:
            return False
        try:
            payload = json.dumps(state.to_dict())
            self._redis.setex(self._redis_key, CB_REDIS_TTL, payload)
            if not self._using_redis:
                logger.info(
                    "[CircuitBreaker:%s] Redis reconnected, state persisted",
                    self.provider_name,
                )
                self._using_redis = True
            return True
        except Exception as exc:
            if self._using_redis:
                logger.warning(
                    "[CircuitBreaker:%s] Redis write failed, using in-memory: %s",
                    self.provider_name,
                    str(exc)[:120],
                )
                self._using_redis = False
            return False

    # ------------------------------------------------------------------
    # State access (unified: Redis first, fallback to in-memory)
    # ------------------------------------------------------------------

    def _get_state(self) -> CircuitBreakerState:
        """Get current state -- Redis preferred, in-memory fallback."""
        redis_state = self._load_from_redis()
        if redis_state is not None:
            return redis_state
        with self._lock:
            return CircuitBreakerState(
                failures=self._mem_state.failures,
                state=self._mem_state.state,
                last_failure=self._mem_state.last_failure,
                opened_at=self._mem_state.opened_at,
            )

    def _set_state(self, state: CircuitBreakerState) -> None:
        """Persist state -- Redis preferred, in-memory fallback."""
        self._save_to_redis(state)
        # Always update in-memory as well (fallback source)
        with self._lock:
            self._mem_state = state

    # ------------------------------------------------------------------
    # Public API (same interface as the old dataclass CircuitBreaker)
    # ------------------------------------------------------------------

    @property
    def is_open(self) -> bool:
        """
        Check if the circuit is open (provider should be skipped).

        State transitions:
          - OPEN + cooldown expired -> HALF_OPEN (admit the one probe)
          - OPEN + cooldown active -> True (skip provider)
          - CLOSED -> False
          - HALF_OPEN -> False for the caller that claims the probe lease,
            True for every other caller until the probe reports
        """
        state = self._get_state()

        if state.state == "closed":
            return False

        if state.state == "half_open":
            # Exactly one test request: whoever claims the probe lease.
            return not self._claim_probe()

        if state.state == "open":
            # Check if cooldown has expired
            if state.opened_at:
                try:
                    opened = datetime.fromisoformat(state.opened_at)
                    elapsed = (datetime.now(timezone.utc) - opened).total_seconds()
                    if elapsed >= self.cooldown_seconds:
                        # Transition to half-open
                        state.state = "half_open"
                        self._set_state(state)
                        logger.info(
                            "[CircuitBreaker:%s] Cooldown expired (%.0fs), transitioning to HALF_OPEN",
                            self.provider_name,
                            elapsed,
                        )
                        return not self._claim_probe()
                except (ValueError, TypeError) as _ts_err:
                    # A malformed opened_at made elapsed uncomputable, so the
                    # breaker silently returned True forever — stuck OPEN until
                    # the Redis TTL expired (in-memory: until process restart),
                    # long outliving the real outage. Instead, log and let one
                    # probe through (HALF_OPEN): if the provider is still down the
                    # probe re-opens with a fresh valid timestamp; if it recovered
                    # the breaker heals.
                    logger.warning(
                        "[CircuitBreaker:%s] Corrupt opened_at (%r): %s — "
                        "forcing HALF_OPEN probe to avoid a stuck-open breaker.",
                        self.provider_name,
                        state.opened_at,
                        _ts_err,
                    )
                    state.state = "half_open"
                    self._set_state(state)
                    return not self._claim_probe()
            return True

        return False

    @property
    def failures(self) -> int:
        """Current failure count."""
        return self._get_state().failures

    def record_failure(self) -> None:
        """Record a provider failure. Opens circuit if threshold reached."""
        state = self._get_state()
        state.failures += 1
        state.last_failure = _now_iso()

        if state.state == "half_open":
            # Test request failed -- reopen circuit
            state.state = "open"
            state.opened_at = _now_iso()
            logger.error(
                "[CircuitBreaker:%s] HALF_OPEN test failed, circuit re-OPENED (failures=%d)",
                self.provider_name,
                state.failures,
            )
        elif state.failures >= self.threshold:
            state.state = "open"
            state.opened_at = _now_iso()
            logger.error(
                "[CircuitBreaker:%s] OPENED -- %d failures >= threshold %d, will retry in %ds",
                self.provider_name,
                state.failures,
                self.threshold,
                self.cooldown_seconds,
            )

        self._set_state(state)
        self._release_probe()

    def record_success(self) -> None:
        """Record a successful call. Resets circuit to closed."""
        prev_state = self._get_state()
        was_half_open = prev_state.state == "half_open"

        new_state = CircuitBreakerState(
            failures=0,
            state="closed",
            last_failure=None,
            opened_at=None,
        )
        self._set_state(new_state)
        self._release_probe()

        if was_half_open:
            logger.info(
                "[CircuitBreaker:%s] HALF_OPEN test succeeded, circuit CLOSED",
                self.provider_name,
            )

    def get_status(self) -> Dict[str, Any]:
        """Get status dict for health endpoint."""
        state = self._get_state()
        result: Dict[str, Any] = {
            "state": state.state,
            "failures": state.failures,
            # Boolean mirror of state for consumers that check is_open (e.g. admin
            # provider-status dashboard). Derived from loaded state WITHOUT calling
            # the is_open property, which has a state-mutating side effect.
            "is_open": state.state == "open",
        }
        if state.last_failure:
            result["last_failure"] = state.last_failure
        if state.opened_at:
            result["opened_at"] = state.opened_at
        result["persistence"] = "redis" if self._using_redis else "memory"
        return result


def get_redis_client_for_cb() -> Optional[Any]:
    """
    Create a synchronous Redis client for circuit breaker use.

    Uses the same connection settings as rate_middleware (settings.build_redis_url()).
    Returns None if redis is not installed or connection fails.
    """
    if not os.getenv("REDIS_URL"):
        # No Redis is configured; production has none (prod-facts.md). Dialling
        # the settings default, redis:6379, cost a 3 s connect timeout and a
        # warning on every provider-chain build: 1,066 in 14 days.
        return None

    try:
        import redis as redis_lib
    except ImportError:
        logger.warning("[CircuitBreaker] redis package not installed, using in-memory only")
        return None

    try:
        from app.core.config import settings

        redis_url = settings.build_redis_url()
        client = redis_lib.from_url(
            redis_url,
            decode_responses=True,
            socket_connect_timeout=3,
            socket_timeout=2,
            retry_on_timeout=True,
        )
        # Verify connectivity
        client.ping()
        logger.info("[CircuitBreaker] Redis connected for circuit breaker persistence")
        return client
    except Exception as exc:
        logger.warning(
            "[CircuitBreaker] Redis unavailable, using in-memory fallback: %s",
            str(exc)[:120],
        )
        return None


def get_all_provider_statuses(
    breakers: Dict[str, "RedisCircuitBreaker"],
) -> Dict[str, Dict[str, Any]]:
    """
    Get circuit breaker status for all providers (for health endpoint).

    Returns:
        {"claude": {"state": "closed", "failures": 0}, ...}
    """
    return {name: cb.get_status() for name, cb in breakers.items()}
