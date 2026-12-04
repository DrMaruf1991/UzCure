"""Privacy regression on the independently deployed API baseline."""

import asyncio
import logging
import httpx
import pytest

from app.services.rehab import pubmed_service as p, ncbi_rate_limiter as n

CANARY = "SYNTHETIC_API_KEY_CANARY_NOT_A_SECRET"


@pytest.mark.usefixtures("reviewed_pubmed_transport")
def test_source_failure_log_never_contains_api_key_canary(monkeypatch, caplog):
    from app.core.config import settings

    monkeypatch.setattr(settings, "NCBI_API_KEY", CANARY)
    monkeypatch.setattr(p, "_NCBI_RETRY_ATTEMPTS", 1)

    class Limiter:
        async def acquire_async(self, max_wait=None):
            pass

        async def defer_async(self, seconds):
            pass

    monkeypatch.setattr(n, "get_ncbi_rate_limiter", lambda: Limiter())

    def handle(req):
        if req.url.path.endswith("esearch.fcgi"):
            return httpx.Response(200, json={"esearchresult": {"idlist": ["123"]}})
        return httpx.Response(429)

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(handle), **kw)
    )
    with caplog.at_level(logging.WARNING, logger=p.__name__):
        asyncio.run(
            p.PubMedService().search(
                "synthetic condition", "synthetic intervention", apply_retraction_filter=False
            )
        )
    assert CANARY not in caplog.text


@pytest.mark.parametrize(
    "kind", ["status", "transport", "missing_request", "unexpected_path", "database"]
)
@pytest.mark.usefixtures("reviewed_pubmed_transport")
def test_failure_diagnostic_preserves_only_safe_technical_identity(caplog, kind):
    path = CANARY if kind == "unexpected_path" else "esummary.fcgi"
    request = httpx.Request("GET", f"https://example.invalid/{path}?api_key={CANARY}")
    if kind in {"status", "unexpected_path"}:
        exc = httpx.HTTPStatusError(
            CANARY, request=request, response=httpx.Response(429, request=request)
        )
    elif kind == "transport":
        exc = httpx.ReadTimeout(CANARY, request=request)
    elif kind == "missing_request":
        exc = httpx.ReadTimeout(CANARY)
    else:
        exc = ValueError("SQL parameters " + CANARY)
    with caplog.at_level(logging.WARNING, logger=p.__name__):
        p._log_failure("test_operation", exc)
    assert CANARY not in caplog.text
    assert type(exc).__name__ in caplog.text
    assert (
        "endpoint=esummary.fcgi" if kind in {"status", "transport"} else "endpoint=unknown"
    ) in caplog.text
    assert ("status=429" if kind in {"status", "unexpected_path"} else "status=None") in caplog.text


@pytest.mark.usefixtures("reviewed_pubmed_transport")
def test_retraction_database_error_does_not_log_parameters_and_still_rolls_back(caplog):
    class Database:
        rolled_back = False

        def query(self, *args):
            raise ValueError("SQL parameters " + CANARY)

        def rollback(self):
            self.rolled_back = True

    db = Database()
    article = p.ArticleResult(
        pmid="123",
        title="Synthetic",
        authors=[],
        journal="Test",
        year="2026",
        url="https://example.invalid/123",
        abstract="Synthetic",
    )
    with caplog.at_level(logging.WARNING, logger=p.__name__):
        assert p.filter_retracted(db, [article]) == ([article], [])
    assert db.rolled_back
    assert CANARY not in caplog.text
    assert "operation=retraction_check" in caplog.text


from tests.unit.retrieval_permission_fixture import (
    retrieval_authority_store as _authority_fixture,
    reviewed_pubmed_transport as _network_fixture,
)  # noqa: E402

retrieval_authority_store = _authority_fixture
reviewed_pubmed_transport = _network_fixture
