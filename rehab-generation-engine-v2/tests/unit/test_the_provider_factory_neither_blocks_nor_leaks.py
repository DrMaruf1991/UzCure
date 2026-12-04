"""UA-3 / OM-45: the provider factory neither blocks the event loop nor leaks pools.

* `preflight_enabled_rows` and `run_llm_preflight` are coroutines, but read
  `llm_provider_configs` with a synchronous SQLAlchemy session on the event-loop
  thread: every request and heartbeat on that loop waits for the database.
* `build_llm_provider` rebuilt the whole provider every 60 s (`_CACHE_TTL_SECONDS`),
  and with it a new `AsyncOpenAI` client and httpx connection pool; the old pool
  was never closed. An unchanged configuration now keeps its client.
"""

from __future__ import annotations

from tests._clock import patch_module_clock
import threading
from types import SimpleNamespace

import pytest

from app.features.plan_generation.infrastructure import llm_factory as factory


class _Query:
    def __init__(self, rows, seen):
        self.rows, self.seen = rows, seen

    def filter(self, *args):
        return self

    def order_by(self, *args):
        return self

    def all(self):
        self.seen.append(threading.get_ident())
        return list(self.rows)


class _Session:
    def __init__(self, rows, seen):
        self.rows, self.seen = rows, seen

    def query(self, *args):
        return _Query(self.rows, self.seen)

    def close(self):
        pass


def _row(key="fixture-key"):
    return SimpleNamespace(
        name="openai",
        default_model="gpt-5.6-terra",
        priority=1,
        is_enabled=True,
        api_key_encrypted=key,
        base_url=None,
        extra_config=None,
    )


@pytest.fixture
def rows(monkeypatch):
    seen: list[int] = []
    configured = [_row()]
    monkeypatch.setattr(factory, "SessionLocal", lambda: _Session(configured, seen))
    monkeypatch.setattr(factory, "_cache", {})
    monkeypatch.setattr(factory, "_row_preflight", {})
    return configured, seen


@pytest.mark.asyncio
async def test_the_row_sweep_reads_the_database_off_the_event_loop(rows, monkeypatch):
    _, seen = rows

    async def ok():
        return {"ok": True, "transient": False, "error_type": None}

    monkeypatch.setitem(factory._PROVIDER_BUILDERS, "openai", lambda k, m: SimpleNamespace(preflight=ok))
    loop_thread = threading.get_ident()
    await factory.preflight_enabled_rows(1)
    assert seen and loop_thread not in seen, "the sweep queried the database on the event loop"


@pytest.mark.asyncio
async def test_the_boot_preflight_builds_the_provider_off_the_event_loop(rows, monkeypatch):
    _, seen = rows

    async def ok():
        return {"ok": True, "transient": False, "error_type": None}

    monkeypatch.setitem(factory._PROVIDER_BUILDERS, "openai", lambda k, m: SimpleNamespace(preflight=ok))
    monkeypatch.setattr(factory, "_accounted_leaf", lambda provider, name="": provider)
    loop_thread = threading.get_ident()
    result = await factory.run_llm_preflight(1)
    assert result["ok"] is True
    assert seen and loop_thread not in seen, "the boot preflight queried the database on the event loop"


def test_an_unchanged_configuration_keeps_its_client_across_rebuilds(rows, monkeypatch):
    configured, _ = rows
    clock = {"now": 1000.0}
    patch_module_clock(monkeypatch, factory, lambda: clock["now"])

    def leaf_client():
        provider = factory.build_llm_provider()
        while getattr(provider, "_inner", None) is not None:
            provider = provider._inner
        return provider._client

    first = leaf_client()
    clock["now"] += factory._CACHE_TTL_SECONDS + 1
    second = leaf_client()
    assert second is first, "a TTL rebuild opened a new client and abandoned the old pool"

    configured[0] = _row(key="rotated-key")
    clock["now"] += factory._CACHE_TTL_SECONDS + 1
    assert leaf_client() is not first, "a changed key must get its own client"
