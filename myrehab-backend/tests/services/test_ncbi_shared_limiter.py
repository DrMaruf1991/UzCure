"""Shared pacing must not fall back to multiplied local budgets on store failure."""
import asyncio
import pytest

from app.services.rehab.ncbi_rate_limiter import SharedNcbiRateLimiter


class UnavailableStore:
    def eval(self, *args):
        raise ConnectionError('shared pacing store unavailable')


def test_sync_acquire_refuses_dispatch_when_shared_store_is_unavailable():
    limiter = SharedNcbiRateLimiter(3, UnavailableStore(), 'test')
    with pytest.raises(ConnectionError, match='shared pacing store unavailable'):
        limiter.acquire_sync()


def test_async_acquire_refuses_dispatch_when_shared_store_is_unavailable():
    limiter = SharedNcbiRateLimiter(3, UnavailableStore(), 'test')
    with pytest.raises(ConnectionError, match='shared pacing store unavailable'):
        asyncio.run(limiter.acquire_async())


def test_cooldown_store_failure_is_not_silently_ignored():
    limiter = SharedNcbiRateLimiter(3, UnavailableStore(), 'test')
    with pytest.raises(ConnectionError):
        limiter.defer_sync(2)
    with pytest.raises(ConnectionError):
        asyncio.run(limiter.defer_async(2))


def test_later_shorter_cooldown_cannot_release_waiters_early(monkeypatch):
    from app.services.rehab import ncbi_rate_limiter as module
    now = [100.0]
    monkeypatch.setattr(module.time, 'monotonic', lambda: now[0])
    limiter = module.NcbiRateLimiter(3)
    limiter.defer_sync(2)
    now[0] = 100.5
    limiter.defer_sync(0.1)
    assert limiter._delay() == pytest.approx(1.5)
    now[0] = 102.0
    assert limiter._delay() == 0
    assert limiter._delay() == pytest.approx(1 / 3)


@pytest.mark.parametrize('rate', [0, -1, float('nan'), float('inf')])
def test_nonfinite_or_nonpositive_rate_cannot_disable_shared_pacing(rate):
    with pytest.raises(ValueError):
        SharedNcbiRateLimiter(rate, UnavailableStore(), 'test')
