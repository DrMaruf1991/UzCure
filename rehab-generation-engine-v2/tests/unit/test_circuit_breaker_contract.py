"""
Circuit breaker contract tests (P2 audit #13).
Uses in-memory fallback only — no Redis required.
"""
from app.services.circuit_breaker import RedisCircuitBreaker


def _breaker(threshold=3, cooldown=120):
    return RedisCircuitBreaker(
        provider_name="test_claude",
        threshold=threshold,
        cooldown_seconds=cooldown,
        redis_client=None,  # forces in-memory fallback
    )


def test_breaker_starts_closed():
    cb = _breaker()
    assert not cb.is_open
    assert cb.failures == 0


def test_breaker_opens_after_threshold_failures():
    cb = _breaker(threshold=3)
    cb.record_failure()
    cb.record_failure()
    assert not cb.is_open, "should still be closed at 2 failures"
    cb.record_failure()
    assert cb.is_open, "should open at threshold=3"


def test_breaker_resets_on_success():
    cb = _breaker(threshold=3)
    cb.record_failure()
    cb.record_failure()
    cb.record_success()
    assert not cb.is_open
    assert cb.failures == 0


def test_breaker_threshold_1():
    cb = _breaker(threshold=1)
    cb.record_failure()
    assert cb.is_open


def test_single_failure_does_not_open_default_breaker():
    cb = _breaker(threshold=3)
    cb.record_failure()
    assert not cb.is_open
