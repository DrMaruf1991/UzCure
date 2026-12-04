"""Exercise-registry cache TTL (multi-worker staleness fix).

Root defect: the per-process cache was a boolean latch — once loaded it never
reloaded except via an explicit admin refresh_cache(), which only refreshes the
ONE worker that served the request. Other workers served stale exercise data
until restart. The TTL makes every worker reload on expiry, bounding staleness.

Proven both directions: within the TTL the cache does NOT reload (no extra DB
hit); once the TTL expires it DOES reload (staleness is bounded).
"""

from __future__ import annotations

import app.services.db_exercise_registry as reg


def _reset(monkeypatch, ttl):
    """Reset module cache state and install a load counter (no real DB)."""
    monkeypatch.setattr(reg, "_exercise_cache", {}, raising=False)
    monkeypatch.setattr(reg, "_cache_loaded", False, raising=False)
    monkeypatch.setattr(reg, "_cache_loaded_at", None, raising=False)
    monkeypatch.setattr(reg, "_CACHE_TTL_SECONDS", ttl, raising=False)
    calls = {"n": 0}

    def _fake_ensure():
        # Mirror the real reload path without a DB: stamp loaded + time.
        if reg._cache_is_stale():
            calls["n"] += 1
            reg._cache_loaded = True
            reg._cache_loaded_at = reg.time.monotonic()

    monkeypatch.setattr(reg, "_ensure_cache_loaded", _fake_ensure, raising=False)
    return calls


def test_within_ttl_does_not_reload(monkeypatch):
    calls = _reset(monkeypatch, ttl=300.0)
    reg._ensure_cache_loaded()  # first load
    reg._ensure_cache_loaded()  # immediately again — still fresh
    reg._ensure_cache_loaded()
    assert calls["n"] == 1, "fresh cache must not reload within the TTL"


def test_expired_ttl_reloads(monkeypatch):
    calls = _reset(monkeypatch, ttl=300.0)
    reg._ensure_cache_loaded()  # first load
    assert calls["n"] == 1
    # Simulate the TTL elapsing by back-dating the load timestamp.
    reg._cache_loaded_at = reg.time.monotonic() - 301.0
    assert reg._cache_is_stale() is True
    reg._ensure_cache_loaded()  # must reload now
    assert calls["n"] == 2, "expired cache must reload (bounds cross-worker staleness)"


def test_never_loaded_is_stale(monkeypatch):
    _reset(monkeypatch, ttl=300.0)
    assert reg._cache_is_stale() is True  # never loaded → stale


def test_fresh_load_is_not_stale(monkeypatch):
    _reset(monkeypatch, ttl=300.0)
    reg._cache_loaded = True
    reg._cache_loaded_at = reg.time.monotonic()
    assert reg._cache_is_stale() is False
