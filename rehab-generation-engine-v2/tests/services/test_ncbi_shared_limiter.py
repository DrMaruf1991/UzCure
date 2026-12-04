"""Shared pacing must retain one budget through store failures and recovery."""
from tests._clock import patch_module_clock
import asyncio
import pytest

from app.services.rehab.ncbi_rate_limiter import SharedNcbiRateLimiter, NcbiPacingUnavailable


class UnavailableStore:
    def eval(self, *args):
        raise ConnectionError('shared pacing store unavailable')


def test_sync_acquire_refuses_when_shared_store_is_unavailable():
    """Independent fallback budgets cannot bound multiple workers together."""
    limiter = SharedNcbiRateLimiter(3, UnavailableStore(), 'test')
    with pytest.raises(NcbiPacingUnavailable):
        limiter.acquire_sync()
    assert limiter._local.min_interval == pytest.approx(1 / 3)


def test_async_acquire_refuses_when_shared_store_is_unavailable():
    limiter = SharedNcbiRateLimiter(10, UnavailableStore(), 'test')
    with pytest.raises(NcbiPacingUnavailable):
        asyncio.run(limiter.acquire_async())
    # Never above NCBI's documented keyless rate while uncoordinated.
    assert limiter._local.min_interval == pytest.approx(1 / 3)


def test_cooldown_is_held_locally_when_the_store_fails(monkeypatch):
    from app.services.rehab import ncbi_rate_limiter as module
    now = [100.0]
    patch_module_clock(monkeypatch, module, lambda: now[0])
    limiter = SharedNcbiRateLimiter(3, UnavailableStore(), 'test')
    limiter.defer_sync(2)
    asyncio.run(limiter.defer_async(2))
    assert limiter._local._next_allowed == pytest.approx(102)
    with pytest.raises(NcbiPacingUnavailable):
        limiter._delay()


def test_store_is_asked_again_after_the_retry_window(monkeypatch):
    from app.services.rehab import ncbi_rate_limiter as module
    now = [100.0]
    patch_module_clock(monkeypatch, module, lambda: now[0])

    class Recovering:
        down = True
        calls = 0

        def eval(self, *args):
            self.calls += 1
            if self.down:
                raise ConnectionError('shared pacing store unavailable')
            return 0

    store = Recovering()
    limiter = SharedNcbiRateLimiter(3, store, 'test')
    for _ in range(2):
        with pytest.raises(NcbiPacingUnavailable):
            limiter._delay()
    assert store.calls == 1  # not re-dialled on every request during the outage
    store.down = False
    now[0] += module._SHARED_STORE_RETRY_S
    assert limiter._delay() == 0 and store.calls == 2


def test_later_shorter_cooldown_cannot_release_waiters_early(monkeypatch):
    from app.services.rehab import ncbi_rate_limiter as module
    now = [100.0]
    patch_module_clock(monkeypatch, module, lambda: now[0])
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
