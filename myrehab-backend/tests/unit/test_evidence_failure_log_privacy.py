"""Privacy regression on the independently deployed API baseline."""

import asyncio
import json
import logging
import httpx
import pytest

from app.services.rehab import pubmed_service as p, ncbi_rate_limiter as n

CANARY = 'SYNTHETIC_API_KEY_CANARY_NOT_A_SECRET'

def test_source_failure_log_never_contains_api_key_canary(monkeypatch,caplog):
    from app.core.config import settings
    monkeypatch.setattr(settings,'NCBI_API_KEY',CANARY)
    monkeypatch.setattr(p,'_NCBI_RETRY_ATTEMPTS',1)
    class Limiter:
        async def acquire_async(self):pass
        async def defer_async(self,seconds):pass
    monkeypatch.setattr(n,'get_ncbi_rate_limiter',lambda:Limiter())
    def handle(req):
        if req.url.path.endswith('esearch.fcgi'):return httpx.Response(200,json={'esearchresult':{'idlist':['123']}})
        return httpx.Response(429)
    client=httpx.AsyncClient
    monkeypatch.setattr(httpx,'AsyncClient',lambda **kw:client(transport=httpx.MockTransport(handle),**kw))
    with caplog.at_level(logging.WARNING,logger=p.__name__):
        asyncio.run(p.PubMedService().search('synthetic condition','synthetic intervention',apply_retraction_filter=False))
    assert CANARY not in caplog.text

@pytest.mark.parametrize('failure_kind',['status','timeout'])
def test_sync_source_failure_never_logs_key_or_clinical_query(monkeypatch,caplog,failure_kind):
    from app.core.config import settings
    monkeypatch.setattr(settings,'NCBI_API_KEY',CANARY)
    monkeypatch.setattr(p,'_NCBI_RETRY_ATTEMPTS',1)
    class Limiter:
        def acquire_sync(self):pass
        def defer_sync(self,seconds):pass
    monkeypatch.setattr(n,'get_ncbi_rate_limiter',lambda:Limiter())
    def handle(req):
        if failure_kind=='timeout':raise httpx.ReadTimeout('Transport detail '+CANARY,request=req)
        return httpx.Response(429)
    client=httpx.Client
    monkeypatch.setattr(httpx,'Client',lambda **kw:client(transport=httpx.MockTransport(handle),**kw))
    with caplog.at_level(logging.WARNING,logger=p.__name__):
        p.search_pubmed_sync(None, 'SYNTHETIC_CLINICAL_QUERY_CANARY','synthetic intervention')
    assert CANARY not in caplog.text
    assert 'SYNTHETIC_CLINICAL_QUERY_CANARY' not in caplog.text

@pytest.mark.parametrize('kind', ['status', 'transport', 'missing_request', 'unexpected_path', 'database'])
def test_failure_diagnostic_preserves_only_safe_technical_identity(caplog, kind):
    path = CANARY if kind == 'unexpected_path' else 'esummary.fcgi'
    request = httpx.Request('GET', f'https://example.invalid/{path}?api_key={CANARY}')
    if kind in {'status', 'unexpected_path'}:
        exc = httpx.HTTPStatusError(CANARY, request=request, response=httpx.Response(429, request=request))
    elif kind == 'transport':
        exc = httpx.ReadTimeout(CANARY, request=request)
    elif kind == 'missing_request':
        exc = httpx.ReadTimeout(CANARY)
    else:
        exc = ValueError('SQL parameters ' + CANARY)
    with caplog.at_level(logging.WARNING, logger=p.__name__):
        p._log_failure('test_operation', exc)
    assert CANARY not in caplog.text
    assert type(exc).__name__ in caplog.text
    assert ('endpoint=esummary.fcgi' if kind in {'status', 'transport'} else 'endpoint=unknown') in caplog.text
    assert ('status=429' if kind in {'status', 'unexpected_path'} else 'status=None') in caplog.text

def test_retraction_database_error_does_not_log_parameters_and_still_rolls_back(caplog):
    class Database:
        rolled_back = False
        def query(self, *args): raise ValueError('SQL parameters ' + CANARY)
        def rollback(self): self.rolled_back = True
    db = Database()
    article = p.ArticleResult(pmid='123', title='Synthetic', authors=[], journal='Test', year='2026',
        url='https://example.invalid/123', abstract='Synthetic')
    with caplog.at_level(logging.WARNING, logger=p.__name__):
        assert p.filter_retracted(db, [article]) == ([article], [])
    assert db.rolled_back
    assert CANARY not in caplog.text
    assert 'operation=retraction_check' in caplog.text

@pytest.mark.parametrize('async_search', [False, True])
def test_mesh_failure_keeps_free_text_fallback_without_logging_database_parameters(monkeypatch, caplog, async_search):
    from app.services.rehab.mesh_ontology_mapper import MeshOntologyMapper
    class Database:
        rolled_back = False
        def rollback(self): self.rolled_back = True
    db = Database()
    def broken(*args, **kwargs): raise ValueError('SQL parameters ' + CANARY)
    monkeypatch.setattr(MeshOntologyMapper, 'build_enhanced_query', broken)
    async def in_thread(db, call): return call()
    async def rollback(call): return call()
    monkeypatch.setattr(p, 'db_in_thread_released', in_thread)
    monkeypatch.setattr(p, 'db_in_thread', rollback)
    calls = []
    def response(client, url, *, params):
        calls.append(params)
        return httpx.Response(200, json={'esearchresult': {'idlist': []}}, request=httpx.Request('GET', url))
    async def aresponse(*args, **kwargs): return response(*args, **kwargs)
    monkeypatch.setattr(p, '_get_with_retry', response)
    monkeypatch.setattr(p, '_aget_with_retry', aresponse)
    with caplog.at_level(logging.WARNING, logger=p.__name__):
        if async_search:
            asyncio.run(p.PubMedService(db).search('synthetic condition', icd10_code='synthetic-code', apply_retraction_filter=False))
        else:
            p.search_pubmed_sync(db, 'synthetic condition', icd10_code='synthetic-code')
    assert calls
    assert CANARY not in caplog.text
    assert ('operation=async_mesh_lookup' if async_search else 'operation=sync_mesh_lookup') in caplog.text
    if async_search: assert db.rolled_back
