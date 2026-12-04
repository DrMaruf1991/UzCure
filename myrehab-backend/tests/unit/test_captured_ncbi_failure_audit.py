"""Replay observed ESearch200 then ESummary429x3 without external I/O."""
import asyncio
import json
import logging
from copy import deepcopy

import httpx
import pytest
from app.services.rehab import pubmed_service as p, ncbi_rate_limiter as n

CANARY = 'SYNTHETIC_API_KEY_CANARY_NOT_A_SECRET'

@pytest.mark.parametrize('summary_status', [200,429])
@pytest.mark.parametrize('retry_after', [None,'2'])
def test_every_http_attempt_draws_shared_budget_and_final429_cools_peers(monkeypatch, summary_status, retry_after):
    events=[]; waits=[]; observed=[]
    class Limiter:
        async def acquire_async(self): events.append('grant')
        async def defer_async(self,seconds): events.append(('defer',seconds))
    def handle(req):
        events.append(req.url.path.rsplit('/',1)[-1])
        if req.url.path.endswith('esearch.fcgi'):return httpx.Response(200,json={'esearchresult':{'idlist':['123']}})
        if req.url.path.endswith('esummary.fcgi'):
            return httpx.Response(summary_status,headers={'Retry-After':retry_after} if retry_after else {},json={'result':{}})
        return httpx.Response(200,text='<PubmedArticleSet/>')
    client=httpx.AsyncClient
    monkeypatch.setattr(httpx,'AsyncClient',lambda **kw:client(transport=httpx.MockTransport(handle),**kw))
    monkeypatch.setattr(n,'get_ncbi_rate_limiter',lambda:Limiter())
    async def sleep(seconds): waits.append(seconds)
    monkeypatch.setattr(asyncio,'sleep',sleep)
    async def run():
        with p.capture_ncbi_requests() as capture:
            articles,audit=await p.PubMedService().search('synthetic condition','synthetic intervention',apply_retraction_filter=False)
            observed.extend(capture)
        return articles,audit
    articles,audit=asyncio.run(run())
    endpoints=[e for e in events if isinstance(e,str) and e!='grant']
    assert events.count('grant')==len(endpoints)==len(observed)
    for idx,event in enumerate(events):
        if isinstance(event,str) and event!='grant': assert events[idx-1]=='grant'
    if summary_status==429:
        # A throttle that never lifts is waited out inside the 12 s budget, with
        # backoff capped at 4 s and Retry-After as its floor, then reported:
        # no Retry-After -> waits 0.5+1+2+4+4 = 11.5 s, six attempts;
        # Retry-After 2  -> waits 2+2+2+4 = 10 s, five attempts.
        # Every 429, the last included, cools peers by the same capped delay.
        attempts = 5 if retry_after else 6
        assert endpoints==['esearch.fcgi']+['esummary.fcgi']*attempts
        assert not articles and audit.source=='pubmed_error'
        assert waits==([2.0,2.0,2.0,4.0] if retry_after else [0.5,1.0,2.0,4.0,4.0])
        deferred=[e[1] for e in events if isinstance(e,tuple)]
        assert deferred==([2.0,2.0,2.0,4.0,4.0] if retry_after else [0.5,1.0,2.0,4.0,4.0,4.0])
        assert [x['http_status'] for x in observed]==[200]+[429]*attempts
    else:
        assert endpoints==['esearch.fcgi','esummary.fcgi','efetch.fcgi']
        assert not waits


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


def test_required_source_failure_has_no_completed_pack_without_checkpoint_adapter(monkeypatch):
    from app.features.plan_generation.domain.errors import EvidenceSourceUnreachable
    from tests.bench import candidate_hooks
    from tests.bench.fixtures import BenchEvidence
    from tests.unit.test_october_policy_execution import run
    monkeypatch.setattr(candidate_hooks,'AUTHORED_STATEMENT_COUNT',12)
    class Mixed(BenchEvidence):
        returned=[]
        async def retrieve(self,q):
            if q.query_id=='failed-query':
                await asyncio.sleep(0.01)
                raise EvidenceSourceUnreachable('captured upstream summary429 exhaustion')
            result=await super().retrieve(q)
            self.returned.extend(result)
            return result
    def assess(req,value):
        value=candidate_hooks.assess(req,value)
        first=deepcopy(value['evidence_queries'][0]);first.update(query_id='successful-query',status='REQUIRED')
        second=deepcopy(first);second.update(query_id='failed-query',condition='independent second condition')
        value['evidence_queries']=[first,second]
        return value
    evidence=Mixed()
    outcome,provider,_=run(hooks={'assess_patient_context':assess},evidence=evidence)
    assert evidence.returned
    assert outcome.disposition=='TECHNICAL_FAILURE'
    assert outcome.failure=='evidence_source_unreachable'
    assert len(outcome.logical_stages)==1 and outcome.artifact is None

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
