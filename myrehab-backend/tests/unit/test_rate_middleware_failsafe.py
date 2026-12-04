from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.rate_middleware import (
    BurstProtectionMiddleware,
    RateLimitMiddleware,
    RateLimiterManager,
    RedisRateLimiter,
    _rate_limit_disabled,
    _manager,
)


@pytest.fixture
def app_client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    # Force middleware execution in test environment.
    monkeypatch.setattr("app.core.rate_middleware._rate_limit_disabled_for_tests", lambda: False)

    app = FastAPI()
    app.add_middleware(BurstProtectionMiddleware, requests_per_second=20)
    app.add_middleware(RateLimitMiddleware, requests_per_minute=100)

    @app.get("/ping")
    def ping() -> dict[str, str]:
        return {"status": "ok"}

    return TestClient(app)


@pytest.mark.asyncio
async def test_rate_limit_falls_back_to_memory_with_lower_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    redis_limiter = RedisRateLimiter(redis_url="redis://localhost:6379/0")

    def _fake_get_limiter() -> tuple[Any, str]:
        _manager._mode = "redis"
        return redis_limiter, "redis"

    monkeypatch.setattr(_manager, "get_limiter", _fake_get_limiter)

    def _raise_connection_error(*args: Any, **kwargs: Any) -> tuple[bool, int]:
        raise ConnectionError("redis unavailable")

    monkeypatch.setattr(redis_limiter, "check_rate_limit", _raise_connection_error)

    captured: dict[str, int] = {}

    async def _capture_memory_limit(key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        captured["limit"] = limit
        captured["window"] = window_seconds
        return True, 1

    monkeypatch.setattr(_manager._memory_limiter, "check_rate_limit", _capture_memory_limit)

    app = FastAPI()
    app.add_middleware(RateLimitMiddleware, requests_per_minute=100)

    @app.get("/ping")
    def ping() -> dict[str, str]:
        return {"status": "ok"}

    client = TestClient(app)

    # Ensure middleware runs.
    monkeypatch.setattr("app.core.rate_middleware._rate_limit_disabled_for_tests", lambda: False)

    response = client.get("/ping")

    assert response.status_code == 200
    assert captured["limit"] == 50
    assert captured["window"] == 60
    assert _manager._mode == "memory"


def test_burst_protection_falls_back_and_blocks_when_memory_limit_exceeded(
    app_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    redis_limiter = RedisRateLimiter(redis_url="redis://localhost:6379/0")

    def _fake_get_limiter() -> tuple[Any, str]:
        _manager._mode = "redis"
        return redis_limiter, "redis"

    monkeypatch.setattr(_manager, "get_limiter", _fake_get_limiter)

    def _raise_connection_error(*args: Any, **kwargs: Any) -> bool:
        raise ConnectionError("redis unavailable")

    monkeypatch.setattr(redis_limiter, "is_blocked", _raise_connection_error)

    async def _memory_is_blocked(ip: str) -> bool:
        return False

    check_calls: list[tuple[str, int, int]] = []

    async def _memory_burst_check(key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        check_calls.append((key, limit, window_seconds))
        # RateLimitMiddleware can run before burst middleware and shares the same limiter.
        if key.startswith("rate:"):
            return True, 1
        if key.startswith("burst:"):
            assert limit == 10
            assert window_seconds == 1
            return False, limit
        return True, 1

    blocked: dict[str, bool] = {"called": False}

    async def _memory_block_ip(ip: str, seconds: int) -> None:
        blocked["called"] = True
        assert seconds == 300

    monkeypatch.setattr(_manager._memory_limiter, "is_blocked", _memory_is_blocked)
    monkeypatch.setattr(_manager._memory_limiter, "check_rate_limit", _memory_burst_check)
    monkeypatch.setattr(_manager._memory_limiter, "block_ip", _memory_block_ip)

    response = app_client.get("/ping")

    assert response.status_code == 429
    assert response.json()["error"]["code"] == "RATE_LIMITED"
    assert blocked["called"] is True
    assert any(
        key.startswith("burst:") and limit == 10 and window_seconds == 1
        for key, limit, window_seconds in check_calls
    )


def test_session_context_probe_bypasses_global_and_burst_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.core.rate_middleware._rate_limit_disabled_for_tests", lambda: False)

    observed_checks: list[str] = []

    class RejectingLimiter:
        async def is_blocked(self, identity: str) -> bool:
            observed_checks.append(f"blocked:{identity}")
            return True

        async def check_rate_limit(
            self, key: str, limit: int, window_seconds: int
        ) -> tuple[bool, int]:
            observed_checks.append(key)
            return False, limit

    monkeypatch.setattr(_manager, "get_limiter", lambda: (RejectingLimiter(), "memory"))

    app = FastAPI()
    app.add_middleware(BurstProtectionMiddleware, requests_per_second=1)
    app.add_middleware(RateLimitMiddleware, requests_per_minute=1)

    @app.get("/api/auth/session-context")
    def session_context() -> dict[str, bool]:
        return {"authenticated": False}

    @app.get("/api/protected")
    def protected() -> dict[str, str]:
        return {"status": "ok"}

    client = TestClient(app)

    session_response = client.get("/api/auth/session-context")
    protected_response = client.get("/api/protected")

    assert session_response.status_code == 200
    assert session_response.json() == {"authenticated": False}
    assert protected_response.status_code == 429
    assert observed_checks
    assert all("session-context" not in check for check in observed_checks)


def test_rate_limiter_manager_reconnect_backoff_and_reset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = RateLimiterManager()
    manager._redis_enabled = True
    manager._mode = "memory"

    class _DummyRedisLimiter:
        def __init__(self) -> None:
            self.available = False

        def is_connected(self) -> bool:
            return self.available

    dummy = _DummyRedisLimiter()
    manager._redis_limiter = dummy

    now = {"value": 100.0}
    monkeypatch.setattr("app.core.rate_middleware.time.monotonic", lambda: now["value"])

    assert manager._next_reconnect_delay_seconds == 1.0
    assert manager._try_redis_reconnect() is False
    assert manager._next_reconnect_delay_seconds == 2.0

    # Too soon for the next attempt.
    now["value"] = 101.0
    assert manager._try_redis_reconnect() is False
    assert manager._next_reconnect_delay_seconds == 2.0

    # Enough time elapsed: second failed reconnect doubles delay.
    now["value"] = 102.1
    assert manager._try_redis_reconnect() is False
    assert manager._next_reconnect_delay_seconds == 4.0

    # Recovery: successful reconnect resets delay and mode.
    dummy.available = True
    now["value"] = 106.2
    assert manager._try_redis_reconnect() is True
    assert manager._next_reconnect_delay_seconds == 1.0
    assert manager._mode == "redis"


def test_rate_limit_disabled_when_rate_limit_enabled_false(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "false")
    monkeypatch.delenv("DISABLE_RATE_LIMIT", raising=False)
    assert _rate_limit_disabled() is True


def test_rate_limit_enabled_overrides_legacy_disable_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("DISABLE_RATE_LIMIT", "1")
    assert _rate_limit_disabled() is False
