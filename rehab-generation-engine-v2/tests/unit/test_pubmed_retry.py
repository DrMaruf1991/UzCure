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






@pytest.mark.usefixtures("reviewed_pubmed_transport")
def test_async_retries_transient_then_succeeds():
    c = _AsyncClient([httpx.ConnectError("x"), 500, 200])
    resp = asyncio.run(p._aget_with_retry(c, "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi", params={}))
    assert resp.status_code == 200
    assert c.calls == 3


# ── does NOT retry non-transient ────────────────────────────────────────────




@pytest.mark.usefixtures("reviewed_pubmed_transport")
def test_async_does_not_retry_404():
    c = _AsyncClient([404, 200])
    resp = asyncio.run(p._aget_with_retry(c, "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi", params={}))
    assert resp.status_code == 404
    assert c.calls == 1


# ── re-raises after exhaustion (fail-open preserved upstream) ────────────────




@pytest.mark.usefixtures("reviewed_pubmed_transport")
def test_async_returns_last_transient_status_after_exhaustion():
    # Persistent 503: no exception to raise → returns the final 503 so the
    # caller's raise_for_status() handles it (→ existing empty-evidence path).
    c = _AsyncClient([503, 503, 503])
    resp = asyncio.run(p._aget_with_retry(c, "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi", params={}))
    assert resp.status_code == 503
    assert c.calls == 3

from tests.unit.retrieval_permission_fixture import retrieval_authority_store, reviewed_pubmed_transport  # noqa: F401,E402
