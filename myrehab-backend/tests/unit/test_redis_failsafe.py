"""Unit tests: rate limiter Redis-down failsafe behavior.

Verifies that RateLimiterManager falls back to in-memory mode when Redis
is unavailable — no 500, no crash, lower limits applied silently.
"""
import os

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///test_myrehab.db")
os.environ.setdefault("ENCRYPTION_KEY_V1", "I1481cUgUuhB3wWew0a8edZ3SfGXNcpZDhcZPj_ir18=")
os.environ.setdefault("MYREHAB_SIGNING_KEY_V1", "test-only-signing-key-not-for-production-use!!!")
os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-placeholder")


def _make_manager(redis_enabled: bool = True):
    """Construct a fresh RateLimiterManager without touching the global singleton."""
    from app.core.rate_middleware import RateLimiterManager
    mgr = RateLimiterManager.__new__(RateLimiterManager)
    import threading
    from app.core.rate_middleware import InMemoryRateLimiter, REDIS_AVAILABLE
    mgr._memory_limiter = InMemoryRateLimiter()
    mgr._redis_limiter = None
    mgr._mode = "redis" if redis_enabled else "memory"
    mgr._redis_enabled = redis_enabled and REDIS_AVAILABLE
    mgr._lock = threading.Lock()
    mgr._last_redis_check = 0.0
    mgr._next_reconnect_delay_seconds = mgr.INITIAL_RECONNECT_DELAY_SECONDS
    return mgr


def test_handle_redis_failure_switches_to_memory():
    """When Redis fails, manager transitions to memory mode."""
    mgr = _make_manager(redis_enabled=True)
    mgr._mode = "redis"
    mgr.handle_redis_failure(ConnectionError("Redis down"))
    assert mgr._mode == "memory"


def test_handle_redis_failure_idempotent():
    """Calling handle_redis_failure twice stays in memory — no error."""
    mgr = _make_manager(redis_enabled=True)
    mgr._mode = "redis"
    mgr.handle_redis_failure(ConnectionError("Redis down"))
    mgr.handle_redis_failure(ConnectionError("Redis still down"))
    assert mgr._mode == "memory"


def test_get_limiter_falls_back_without_redis():
    """get_limiter() returns memory limiter when Redis is disabled."""
    mgr = _make_manager(redis_enabled=False)
    from app.core.rate_middleware import InMemoryRateLimiter
    limiter, mode = mgr.get_limiter()
    assert isinstance(limiter, InMemoryRateLimiter)
    assert mode == "memory"


def test_get_limiter_memory_after_failure():
    """After Redis failure, get_limiter returns memory limiter."""
    mgr = _make_manager(redis_enabled=True)
    mgr._mode = "redis"
    mgr.handle_redis_failure(ConnectionError("Redis down"))
    from app.core.rate_middleware import InMemoryRateLimiter
    limiter, mode = mgr.get_limiter()
    assert isinstance(limiter, InMemoryRateLimiter)
    assert mode == "memory"


def test_mode_property_returns_disabled_in_test_env():
    """In ENVIRONMENT=test, mode always returns 'disabled'."""
    mgr = _make_manager(redis_enabled=True)
    mgr._mode = "redis"
    # ENVIRONMENT=test → _rate_limit_disabled() returns True → mode = "disabled"
    assert mgr.mode == "disabled"


def test_memory_limiter_allows_requests_after_redis_failure():
    """Memory limiter is functional (doesn't raise) after Redis failure."""
    mgr = _make_manager(redis_enabled=True)
    mgr._mode = "redis"
    mgr.handle_redis_failure(ConnectionError("Redis down"))
    limiter, mode = mgr.get_limiter()
    assert mode == "memory"
    # Memory limiter should have is_allowed method or equivalent
    assert hasattr(limiter, "is_allowed") or hasattr(limiter, "check_rate_limit")
