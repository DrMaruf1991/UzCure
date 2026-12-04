"""Tests for the DB-driven LLM factory.

Verifies row-to-provider mapping, priority ordering, fallback nesting,
unknown-name skip, init-failure skip, and bootstrap behaviour when the
`llm_provider_configs` table is empty. Uses an in-memory fake session so
the test does not require a running Postgres.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.features.plan_generation.application.spend_ledger import (
    SpendTrackingLLMProvider,
)
from app.features.plan_generation.infrastructure import llm_factory
from app.features.plan_generation.infrastructure.rate_limit_retry_provider import (
    RateLimitRetryLLMProvider,
)
from app.features.plan_generation.infrastructure.fallback_provider import (
    FallbackLLMProvider,
)


# ──────────────────────────────────────────────────────────────────────────
# Fake DB session — yields a fixed list of rows
# ──────────────────────────────────────────────────────────────────────────


class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def all(self):
        return list(self._rows)


class _FakeSession:
    def __init__(self, rows):
        self._rows = rows

    def query(self, *args, **kwargs):
        return _FakeQuery(self._rows)

    def close(self):
        pass


def _chain(provider):
    """Unwrap the accounting/retry wrappers to reach the real provider chain.

    `build_llm_provider()` returns
    RateLimitRetry(chain), with Recording(SpendTracking(leaf)) on each leaf; the
    ledger is the outermost wrapper. These tests are about which
    PROVIDERS the factory selects and in what order, not about how many
    cross-cutting wrappers sit above them, so they unwrap by wrapper TYPE
    rather than by a hardcoded number of `._inner` hops — otherwise every
    future wrapper silently breaks six unrelated tests.
    """
    seen = 0
    while isinstance(
        provider,
        (RecordingLLMProvider, SpendTrackingLLMProvider, RateLimitRetryLLMProvider),
    ):
        provider = provider._inner
        seen += 1
        assert seen < 8, "wrapper chain did not terminate"
    return provider


def _row(name, *, model, priority=100, key="key"):
    return SimpleNamespace(
        name=name,
        default_model=model,
        priority=priority,
        is_enabled=True,
        api_key_encrypted=key,
    )


@pytest.fixture(autouse=True)
def _clear_cache(monkeypatch):
    # This file pins row-to-provider mechanics (priority order, unknown-name
    # skip, init-failure skip, caching) with "anthropic"/"gemini" fixture rows,
    # independent of C2's tier-aware admission gate (P1-T6, _TIER_AWARE_PROVIDERS).
    # Widen it here so those rows are admitted the way they were before that
    # gate existed; tier-admission itself is covered by test_provider_policy_c2.py.
    monkeypatch.setattr(
        llm_factory, "_TIER_AWARE_PROVIDERS", frozenset({"anthropic", "openai", "gemini"})
    )
    llm_factory.invalidate_cache()
    yield
    llm_factory.invalidate_cache()


# ──────────────────────────────────────────────────────────────────────────
# Build paths
# ──────────────────────────────────────────────────────────────────────────


def test_single_row_returns_one_accounted_provider(monkeypatch):
    sentinel = SimpleNamespace(name="anthropic-only")

    def fake_anthropic(key, model):
        sentinel.captured = (key, model)
        return sentinel

    monkeypatch.setitem(llm_factory._PROVIDER_BUILDERS, "anthropic", fake_anthropic)

    session = _FakeSession([_row("anthropic", model="claude-opus-4-7")])
    monkeypatch.setattr(llm_factory, "SessionLocal", lambda: session)

    provider = llm_factory.build_llm_provider()
    # Retry wraps this leaf, not a chain (C2, _accounted_leaf): with one row
    # there is no chain to wrap, only the leaf's own retry.
    assert isinstance(provider, RateLimitRetryLLMProvider)

    assert _chain(provider) is sentinel
    assert sentinel.captured == ("key", "claude-opus-4-7")


def test_multiple_rows_build_priority_ordered_failover_chain(monkeypatch):
    """FAILOVER POLICY (2026-07-07, retry scope narrowed by C2/P1-T6): with
    backups configured, build a nested FallbackLLMProvider so a transient
    primary failure fails over. Chain order follows `priority` ascending:
    anthropic -> Fallback(openai -> gemini). The chain itself carries no retry
    wrapper any more — each leaf owns its own (_accounted_leaf), so a 429
    retries its own leg and never replays the whole chain from the primary."""
    a = SimpleNamespace(label="anthropic")
    b = SimpleNamespace(label="openai")
    c = SimpleNamespace(label="gemini")

    monkeypatch.setitem(llm_factory._PROVIDER_BUILDERS, "anthropic", lambda k, m: a)
    monkeypatch.setitem(llm_factory._PROVIDER_BUILDERS, "openai", lambda k, m: b)
    monkeypatch.setitem(llm_factory._PROVIDER_BUILDERS, "gemini", lambda k, m: c)

    rows = [
        _row("anthropic", model="claude-opus-4-7", priority=1),
        _row("openai", model="gpt-5", priority=2),
        _row("gemini", model="gemini-2.5-flash", priority=3),
    ]
    session = _FakeSession(rows)
    monkeypatch.setattr(llm_factory, "SessionLocal", lambda: session)

    provider = llm_factory.build_llm_provider()
    chain = provider
    assert isinstance(chain, FallbackLLMProvider)
    assert _chain(chain._primary) is a  # anthropic is primary (lowest priority number)
    assert isinstance(chain._fallback, FallbackLLMProvider)  # nested
    assert _chain(chain._fallback._primary) is b and _chain(chain._fallback._fallback) is c


def test_unknown_provider_name_skipped(monkeypatch):
    a = SimpleNamespace(label="anthropic")
    monkeypatch.setitem(llm_factory._PROVIDER_BUILDERS, "anthropic", lambda k, m: a)

    rows = [
        _row("future-provider", model="x", priority=1),  # unknown — skipped
        _row("anthropic", model="claude-opus-4-7", priority=2),
    ]
    session = _FakeSession(rows)
    monkeypatch.setattr(llm_factory, "SessionLocal", lambda: session)

    assert _chain(llm_factory.build_llm_provider()) is a


def test_init_failure_skips_row(monkeypatch):
    a = SimpleNamespace(label="anthropic")

    def boom(key, model):
        raise RuntimeError("bad key")

    monkeypatch.setitem(llm_factory._PROVIDER_BUILDERS, "openai", boom)
    monkeypatch.setitem(llm_factory._PROVIDER_BUILDERS, "anthropic", lambda k, m: a)

    rows = [
        _row("openai", model="gpt-5", priority=1),  # raises — skipped
        _row("anthropic", model="claude-opus-4-7", priority=2),
    ]
    session = _FakeSession(rows)
    monkeypatch.setattr(llm_factory, "SessionLocal", lambda: session)

    assert _chain(llm_factory.build_llm_provider()) is a


def test_empty_table_falls_back_to_env_bootstrap(monkeypatch):
    sentinel = SimpleNamespace(label="bootstrap")
    monkeypatch.setattr(llm_factory, "_bootstrap_from_env", lambda: sentinel)

    session = _FakeSession([])
    monkeypatch.setattr(llm_factory, "SessionLocal", lambda: session)

    assert _chain(llm_factory.build_llm_provider()) is sentinel


# ──────────────────────────────────────────────────────────────────────────
# Cache behaviour
# ──────────────────────────────────────────────────────────────────────────


def test_cache_returns_same_instance_within_ttl(monkeypatch):
    a = SimpleNamespace(label="anthropic")
    monkeypatch.setitem(llm_factory._PROVIDER_BUILDERS, "anthropic", lambda k, m: a)

    calls = {"n": 0}

    def session_factory():
        calls["n"] += 1
        return _FakeSession([_row("anthropic", model="claude-opus-4-7")])

    monkeypatch.setattr(llm_factory, "SessionLocal", session_factory)

    p1 = llm_factory.build_llm_provider()
    p2 = llm_factory.build_llm_provider()
    assert p1 is p2
    assert calls["n"] == 1  # second call hit the cache


def test_invalidate_cache_forces_rebuild(monkeypatch):
    a1 = SimpleNamespace(label="v1")
    a2 = SimpleNamespace(label="v2")

    seq = iter([a1, a2])
    monkeypatch.setitem(llm_factory._PROVIDER_BUILDERS, "anthropic", lambda k, m: next(seq))
    monkeypatch.setattr(
        llm_factory,
        "SessionLocal",
        lambda: _FakeSession([_row("anthropic", model="claude-opus-4-7")]),
    )

    assert _chain(llm_factory.build_llm_provider()) is a1
    llm_factory.invalidate_cache()
    assert _chain(llm_factory.build_llm_provider()) is a2


# ──────────────────────────────────────────────────────────────────────────
# Bootstrap primary selection (regression: RC-5, 2026-08-30)
#
# `_bootstrap_from_env` used to `return AnthropicLLMProvider()` unconditionally.
# That made an unkeyed/unfunded Anthropic account a total generation outage even
# when a funded OpenAI key was configured — reproduced live as job 0c85949d
# (Anthropic 401 at complexity_profile) with OPENAI_API_KEY set and working.
# WHICH vendor is primary must come from configuration. Primary-only authoring
# (clinical-safety policy, owner 2026-07-01) is unchanged and asserted below.
# ──────────────────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _hermetic_factory_state():
    """llm_factory keeps MODULE-LEVEL mutable state: a provider cache and a
    circuit-breaker registry keyed by provider name. Neither is reset between
    tests, so state written here leaked into test_llm_factory_failover and
    opened its breakers before it ran (`primary_exc=circuit_open`) - the tests
    passed alone and failed together. Snapshot and restore both so these cases
    cannot perturb any other module.
    """
    cache = dict(llm_factory._cache)
    breakers = dict(llm_factory._breakers)
    llm_factory._cache.clear()
    llm_factory._breakers.clear()
    try:
        yield
    finally:
        llm_factory._cache.clear()
        llm_factory._cache.update(cache)
        llm_factory._breakers.clear()
        llm_factory._breakers.update(breakers)


def _keys(monkeypatch, **kw):
    base = {"openai": "", "anthropic": "", "gemini": ""}
    base.update(kw)
    monkeypatch.setattr(llm_factory, "_bootstrap_keys", lambda: base)


def _record_builders(monkeypatch):
    built: list[tuple[str, str]] = []

    def make(name):
        def _b(key, model):
            built.append((name, key))
            return SimpleNamespace(label=name, _model=model)

        return _b

    monkeypatch.setattr(
        llm_factory,
        "_PROVIDER_BUILDERS",
        {n: make(n) for n in ("openai", "anthropic", "gemini")},
    )
    return built


def test_bootstrap_prefers_openai_when_both_keys_present(monkeypatch):
    """A funded OpenAI key must win over a present-but-broken Anthropic key."""
    _keys(monkeypatch, openai="sk-openai", anthropic="sk-anthropic")
    built = _record_builders(monkeypatch)

    provider = llm_factory._bootstrap_from_env()

    assert [n for n, _ in built] == ["openai"]
    assert provider.label == "openai"
    # Primary-only: exactly one provider is constructed, never a failover chain.
    assert not isinstance(provider, FallbackLLMProvider)


def test_bootstrap_uses_anthropic_when_it_is_the_only_key(monkeypatch):
    """Preference order must not become an OpenAI hardcode in the other direction."""
    _keys(monkeypatch, anthropic="sk-anthropic")
    built = _record_builders(monkeypatch)

    provider = llm_factory._bootstrap_from_env()

    assert [n for n, _ in built] == ["anthropic"]
    assert provider.label == "anthropic"


def test_bootstrap_fails_closed_when_no_provider_is_configured(monkeypatch):
    """No key anywhere must raise a typed error, not a guaranteed-401 provider."""
    from app.features.plan_generation.domain.errors import LLMUpstreamError

    _keys(monkeypatch)
    _record_builders(monkeypatch)

    with pytest.raises(LLMUpstreamError) as exc:
        llm_factory._bootstrap_from_env()

    assert "no provider API key is set" in str(exc.value)
