"""Operational cache revocation and source pacing are not clinical approval."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models.evidence_cache import EvidenceCache
from app.services import cached_evidence_store as store
from app.services.rehab import ncbi_rate_limiter as pacing
from tests.unit.retrieval_permission_fixture import retrieval_authority_store as _authority_store, reviewed_evidence
from tests.fixture_schema import create_tables

retrieval_authority_store = _authority_store


@pytest.fixture
def authority(retrieval_authority_store):
    records = [{"pmid":"123", "url":"https://pubmed.ncbi.nlm.nih.gov/123/", "abstract":value} for value in ("source", "old", "new")]
    with reviewed_evidence(retrieval_authority_store, records) as value:
        yield value


@pytest.fixture
def db():
    engine = create_engine('sqlite:///:memory:')
    create_tables(engine, EvidenceCache)
    with store._l1_lock:
        store._l1_cache.clear()
    with Session(engine) as session:
        yield session
    with store._l1_lock:
        store._l1_cache.clear()


def test_deactivation_revokes_a_warm_cache_hit(db, authority):
    store.store_evidence_rows(db,'revocation fixture','question',[{'pmid':'123','url':'https://pubmed.ncbi.nlm.nih.gov/123/','abstract':'source'}])
    assert store.get_cached_evidence(db,'revocation fixture','question',permission_use=authority)
    db.query(EvidenceCache).update({'is_active':False})
    db.commit()
    assert store.get_cached_evidence(db,'revocation fixture','question',permission_use=authority) is None


def test_future_refresh_time_cannot_extend_source_freshness():
    assert not store._cache_row_is_fresh(datetime.now(timezone.utc)+timedelta(days=7),30)


def test_a_caller_cannot_modify_shared_cached_evidence(db, authority):
    store.store_evidence_rows(db,'mutation fixture','question',[{'pmid':'123','url':'https://pubmed.ncbi.nlm.nih.gov/123/','abstract':'source'}])
    first=store.get_cached_evidence(db,'mutation fixture','question',permission_use=authority)
    first['results'][0]['abstract']='invented'
    assert store.get_cached_evidence(db,'mutation fixture','question',permission_use=authority)['results'][0]['abstract']=='source'


class UnavailableStore:
    def eval(self,*args):
        raise ConnectionError('unavailable')


def test_shared_budget_outage_never_grants_independent_worker_slots():
    for _ in range(4):
        worker=pacing.SharedNcbiRateLimiter(10,UnavailableStore(),'same-key-identity')
        with pytest.raises(RuntimeError,match='shared'):
            worker.acquire_sync(max_wait=0)


@pytest.mark.asyncio
@pytest.mark.usefixtures("reviewed_pubmed_transport")
async def test_pacing_outage_prevents_ncbi_http_dispatch(monkeypatch):
    from app.services.rehab.pubmed_service import _aget_with_retry
    limiter=pacing.SharedNcbiRateLimiter(10,UnavailableStore(),'same-key-identity')
    monkeypatch.setattr(pacing,'get_ncbi_rate_limiter',lambda:limiter)
    class Client:
        calls=0
        async def get(self,*args,**kwargs):
            self.calls+=1
            raise AssertionError('HTTP must not leave an uncoordinated worker')
    client=Client()
    with pytest.raises(RuntimeError,match='shared'):
        await _aget_with_retry(client,'https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi',params={})
    assert client.calls==0


def test_api_key_budget_identity_is_not_split_by_deployment_scope(monkeypatch):
    from types import SimpleNamespace
    import redis
    import app.core.config
    monkeypatch.setenv('NCBI_RATE_LIMIT_REDIS_URL','redis://fixture.invalid/0')
    monkeypatch.setattr(app.core.config,'get_settings',lambda:SimpleNamespace(NCBI_API_KEY='synthetic-test-key'))
    monkeypatch.setattr(redis.Redis,'from_url',lambda *a,**k:UnavailableStore())
    keys=[]
    try:
        for scope in ('preview','staging','production'):
            monkeypatch.setenv('NCBI_RATE_LIMIT_SCOPE',scope)
            pacing.get_ncbi_rate_limiter.cache_clear()
            keys.append(pacing.get_ncbi_rate_limiter()._key)
        assert len(set(keys))==1, 'one provider key has one global budget regardless of deployment label'
        assert all('synthetic-test-key' not in key for key in keys)
    finally:
        pacing.get_ncbi_rate_limiter.cache_clear()


@pytest.mark.asyncio
async def test_pacing_failure_is_source_unavailable_not_empty_literature(monkeypatch):
    from app.services.rehab.pubmed_service import PubMedService
    limiter=pacing.SharedNcbiRateLimiter(10,UnavailableStore(),'same-key-identity')
    monkeypatch.setattr(pacing,'get_ncbi_rate_limiter',lambda:limiter)
    articles,audit=await PubMedService().search('synthetic question','synthetic intervention',restrict_to_rehab=False)
    assert articles==[]
    assert audit.source=='pubmed_error'


def test_another_worker_refresh_replaces_held_orm_cache_state(db, authority):
    store.store_evidence_rows(db,'refresh fixture','question',[{'pmid':'123','url':'https://pubmed.ncbi.nlm.nih.gov/123/','abstract':'old'}])
    held=db.query(EvidenceCache).one()
    assert store.get_cached_evidence(db,'refresh fixture','question',permission_use=authority)['results'][0]['abstract']=='old'
    with Session(db.get_bind()) as other:
        other.query(EvidenceCache).update({'results_json':[{'pmid':'123','url':'https://pubmed.ncbi.nlm.nih.gov/123/','abstract':'new'}],
            'refreshed_at':datetime.now(timezone.utc)},synchronize_session=False)
        other.commit()
    assert held.results_json[0]['abstract']=='old'  # original session identity map is stale
    assert store.get_cached_evidence(db,'refresh fixture','question',permission_use=authority)['results'][0]['abstract']=='new'

from tests.unit.retrieval_permission_fixture import reviewed_pubmed_transport  # noqa: F401,E402
