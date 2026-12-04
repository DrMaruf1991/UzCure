"""Tests for the DB-driven LLM factory.

Verifies row-to-provider mapping, primary-only authoring, unknown-name skip,
init-failure skip, and bootstrap behaviour when the `llm_provider_configs`
table is empty. Uses an in-memory fake session so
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
    # Row mechanics are pinned with fixture builders; a second admitted name
    # ("future") stands in for a tier-aware adapter that does not exist yet, so
    # primary-only authoring is asserted. Tier admission itself is covered by
    # test_provider_policy_c2.py and test_the_engine_reaches_only_the_provider_it_routes.py.
    monkeypatch.setattr(llm_factory, "_TIER_AWARE_PROVIDERS", frozenset({"openai", "future"}))
    llm_factory.invalidate_cache()
    yield
    llm_factory.invalidate_cache()


# ──────────────────────────────────────────────────────────────────────────
# Build paths
# ──────────────────────────────────────────────────────────────────────────


def test_single_row_returns_one_accounted_provider(monkeypatch):
    sentinel = SimpleNamespace(name="openai-only")

    def fake_openai(key, model):
        sentinel.captured = (key, model)
        return sentinel

    monkeypatch.setitem(llm_factory._PROVIDER_BUILDERS, "openai", fake_openai)
    session = _FakeSession([_row("openai", model="gpt-5.6-terra")])
    monkeypatch.setattr(llm_factory, "SessionLocal", lambda: session)

    provider = llm_factory.build_llm_provider()
    # Retry wraps the leaf (C2, _accounted_leaf).
    assert isinstance(provider, RateLimitRetryLLMProvider)
    assert _chain(provider) is sentinel
    assert sentinel.captured == ("key", "gpt-5.6-terra")


def test_two_admitted_rows_still_author_with_the_primary_only(monkeypatch):
    """Primary-only clinical authoring (owner, 2026-07-01): no failover chain
    exists (LM-23); a second admitted row is never a backup author."""
    a = SimpleNamespace(label="openai")
    b = SimpleNamespace(label="future")
    monkeypatch.setitem(llm_factory._PROVIDER_BUILDERS, "openai", lambda k, m: a)
    monkeypatch.setitem(llm_factory._PROVIDER_BUILDERS, "future", lambda k, m: b)
    rows = [_row("openai", model="gpt-5", priority=1), _row("future", model="x", priority=2)]
    monkeypatch.setattr(llm_factory, "SessionLocal", lambda: _FakeSession(rows))

    assert _chain(llm_factory.build_llm_provider()) is a


def test_unknown_provider_name_skipped(monkeypatch):
    a = SimpleNamespace(label="openai")
    monkeypatch.setitem(llm_factory._PROVIDER_BUILDERS, "openai", lambda k, m: a)
    rows = [
        _row("future-provider", model="x", priority=1),  # unknown — skipped
        _row("openai", model="gpt-5", priority=2),
    ]
    monkeypatch.setattr(llm_factory, "SessionLocal", lambda: _FakeSession(rows))

    assert _chain(llm_factory.build_llm_provider()) is a


def test_init_failure_of_the_selected_vendor_fails_closed(monkeypatch):
    """Owner decision 2026-10-12 (PLAN_LLM_PROVIDER): one selected vendor, no
    silent fallback to another. A selected row that cannot be built used to hand
    the plan to the next row's vendor; it is now a typed configuration failure,
    and the other vendor's row is never built."""
    from app.features.plan_generation.domain.errors import LLMUpstreamError

    built: list[str] = []

    def boom(key, model):
        raise RuntimeError("bad key")

    def other(key, model):
        built.append("future")
        return SimpleNamespace(label="future")

    monkeypatch.setitem(llm_factory._PROVIDER_BUILDERS, "openai", boom)
    monkeypatch.setitem(llm_factory._PROVIDER_BUILDERS, "future", other)
    rows = [_row("openai", model="gpt-5", priority=1), _row("future", model="x", priority=2)]
    monkeypatch.setattr(llm_factory, "SessionLocal", lambda: _FakeSession(rows))

    with pytest.raises(LLMUpstreamError):
        llm_factory.build_llm_provider()
    assert built == []


def test_empty_table_falls_back_to_env_bootstrap(monkeypatch):
    sentinel = SimpleNamespace(label="bootstrap")
    monkeypatch.setattr(llm_factory, "_bootstrap_from_env", lambda: sentinel)
    monkeypatch.setattr(llm_factory, "SessionLocal", lambda: _FakeSession([]))

    assert _chain(llm_factory.build_llm_provider()) is sentinel


# ──────────────────────────────────────────────────────────────────────────
# Cache behaviour
# ──────────────────────────────────────────────────────────────────────────


def test_cache_returns_same_instance_within_ttl(monkeypatch):
    a = SimpleNamespace(label="openai")
    monkeypatch.setitem(llm_factory._PROVIDER_BUILDERS, "openai", lambda k, m: a)
    calls = {"n": 0}

    def session_factory():
        calls["n"] += 1
        return _FakeSession([_row("openai", model="gpt-5")])

    monkeypatch.setattr(llm_factory, "SessionLocal", session_factory)

    p1 = llm_factory.build_llm_provider()
    p2 = llm_factory.build_llm_provider()
    assert p1 is p2
    assert calls["n"] == 1  # second call hit the cache


def test_invalidate_cache_forces_rebuild(monkeypatch):
    a1 = SimpleNamespace(label="v1")
    a2 = SimpleNamespace(label="v2")
    seq = iter([a1, a2])
    monkeypatch.setitem(llm_factory._PROVIDER_BUILDERS, "openai", lambda k, m: next(seq))
    monkeypatch.setattr(
        llm_factory, "SessionLocal", lambda: _FakeSession([_row("openai", model="gpt-5")])
    )

    assert _chain(llm_factory.build_llm_provider()) is a1
    llm_factory.invalidate_cache()
    assert _chain(llm_factory.build_llm_provider()) is a2


# ──────────────────────────────────────────────────────────────────────────
# Bootstrap primary selection (RC-5, 2026-08-30; narrowed by A06-2)
#
# `_bootstrap_from_env` once returned an Anthropic adapter unconditionally, and
# later whichever vendor had a key. Only a provider the router can route may
# author (A06-2); with no OpenAI key the bootstrap fails closed, typed.
# ──────────────────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _hermetic_factory_state():
    """llm_factory keeps a MODULE-LEVEL provider cache; snapshot and restore it
    so these cases cannot perturb any other module."""
    cache = dict(llm_factory._cache)
    llm_factory._cache.clear()
    try:
        yield
    finally:
        llm_factory._cache.clear()
        llm_factory._cache.update(cache)


def _record_builders(monkeypatch):
    built: list[tuple[str, str]] = []

    def _b(key, model):
        built.append(("openai", key))
        return SimpleNamespace(label="openai", _model=model)

    monkeypatch.setattr(llm_factory, "_PROVIDER_BUILDERS", {"openai": _b})
    return built


def test_bootstrap_builds_openai_from_its_key(monkeypatch):
    monkeypatch.setattr(llm_factory, "_bootstrap_keys", lambda: {"openai": "sk-openai"})
    built = _record_builders(monkeypatch)

    provider = llm_factory._bootstrap_from_env()

    assert built == [("openai", "sk-openai")]
    assert provider.label == "openai"


def test_bootstrap_fails_closed_when_no_provider_is_configured(monkeypatch):
    """No key must raise a typed error, not a guaranteed-401 provider."""
    from app.features.plan_generation.domain.errors import LLMUpstreamError

    monkeypatch.setattr(llm_factory, "_bootstrap_keys", lambda: {"openai": ""})
    _record_builders(monkeypatch)

    with pytest.raises(LLMUpstreamError) as exc:
        llm_factory._bootstrap_from_env()

    assert "no provider API key is set" in str(exc.value)


def test_bootstrap_preserves_known_provider_identity_for_timeout_receipts(monkeypatch):
    monkeypatch.setattr(llm_factory, "_bootstrap_keys", lambda: {"openai": "fixture-key"})
    _record_builders(monkeypatch)
    provider=llm_factory._build_from_db(_FakeSession([]))
    assert provider._inner._provider_name == "openai"
