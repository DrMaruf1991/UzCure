"""NCBI/PubMed transient-failure retry (UAT audit P2.4b).

Root defect: NCBI E-utilities returns transient 429/5xx/timeouts, but the
search paths had NO retry — a single blip dropped straight to empty evidence
(degraded plan grounding). These tests prove the retry wrappers retry ONLY
transient conditions, do NOT retry 4xx, and re-raise after exhaustion (so the
caller's existing fail-open — empty evidence — still holds, just after retries).
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

import app.services.rehab.pubmed_service as p


class _Resp:
    def __init__(self, status_code):
        self.status_code = status_code


class _SyncClient:
    """Scripted client: each item is either an Exception (raised) or a status int."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = 0

    def get(self, url, params=None):
        self.calls += 1
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return _Resp(item)


class _AsyncClient:
    def __init__(self, script):
        self.script = list(script)
        self.calls = 0

    async def get(self, url, params=None):
        self.calls += 1
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return _Resp(item)


@pytest.fixture(autouse=True)
def _no_backoff(monkeypatch):
    monkeypatch.setattr(p, "_NCBI_RETRY_BASE_DELAY", 0.0)
    monkeypatch.setattr(p, "_NCBI_RETRY_ATTEMPTS", 3)


# ── retries transient, then succeeds ────────────────────────────────────────


def test_sync_retries_timeout_then_succeeds():
    c = _SyncClient([httpx.ConnectTimeout("t"), httpx.ReadTimeout("t"), 200])
    resp = p._get_with_retry(c, "u", params={})
    assert resp.status_code == 200
    assert c.calls == 3


def test_sync_retries_transient_status_then_succeeds():
    c = _SyncClient([503, 429, 200])
    resp = p._get_with_retry(c, "u", params={})
    assert resp.status_code == 200
    assert c.calls == 3


def test_async_retries_transient_then_succeeds():
    c = _AsyncClient([httpx.ConnectError("x"), 500, 200])
    resp = asyncio.run(p._aget_with_retry(c, "u", params={}))
    assert resp.status_code == 200
    assert c.calls == 3


# ── does NOT retry non-transient ────────────────────────────────────────────


def test_sync_does_not_retry_4xx():
    c = _SyncClient([400, 200])
    resp = p._get_with_retry(c, "u", params={})
    assert resp.status_code == 400  # returned immediately
    assert c.calls == 1


def test_async_does_not_retry_404():
    c = _AsyncClient([404, 200])
    resp = asyncio.run(p._aget_with_retry(c, "u", params={}))
    assert resp.status_code == 404
    assert c.calls == 1


# ── re-raises after exhaustion (fail-open preserved upstream) ────────────────


def test_sync_reraises_after_exhaustion():
    c = _SyncClient([httpx.ReadTimeout("t")] * 3)
    with pytest.raises(httpx.TimeoutException):
        p._get_with_retry(c, "u", params={})
    assert c.calls == 3


def test_async_returns_last_transient_status_after_exhaustion():
    # Persistent 503: no exception to raise → returns the final 503 so the
    # caller's raise_for_status() handles it (→ existing empty-evidence path).
    c = _AsyncClient([503, 503, 503])
    resp = asyncio.run(p._aget_with_retry(c, "u", params={}))
    assert resp.status_code == 503
    assert c.calls == 3
