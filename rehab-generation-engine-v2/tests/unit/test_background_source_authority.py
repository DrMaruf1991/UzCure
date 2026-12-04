"""An admin role or scheduler invocation is not source access/storage authority."""
from types import SimpleNamespace
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from app.models.evidence_cache import EvidenceCache
from app.services import cached_evidence_store as cache
from app.services.rehab.pubmed_service import PubMedService
from tests.fixture_schema import create_tables

@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread":False}, poolclass=StaticPool)
    create_tables(engine, EvidenceCache)
    with Session(engine) as session:
        yield session
    engine.dispose()

@pytest.mark.parametrize("bulk", [False, True])
async def test_unsupported_background_authority_never_dispatches_or_persists(db, monkeypatch, bulk):
    calls = []
    class Article:
        def to_dict(self):
            return {"pmid":"123", "url":"https://pubmed.ncbi.nlm.nih.gov/123/",
                    "title":"Synthetic", "abstract":"Synthetic unreviewed source"}
    async def search(*args, **kwargs):
        calls.append("provider")
        return [Article()], SimpleNamespace(source="pubmed")
    monkeypatch.setattr(PubMedService, "search", search)
    result = await cache.bulk_ingest_common_conditions(db) if bulk else await cache.ingest_from_pubmed(db, "synthetic", "task")
    assert calls == [], "An admin/scheduler invocation supplied no reviewed service authority"
    assert db.query(EvidenceCache).count() == 0
    if bulk:
        assert result["status"] == "blocked_permission" and result["articles_cached"] == 0
        assert result["code"] == "SOURCE_PERMISSION_REQUIRED"
    else:
        assert result is None  # compatible existing admin endpoint maps this to 502

async def test_notification_ingestion_also_requires_service_authority(db, monkeypatch):
    from app.services.eb_ingestion_service import EBIngestionService
    calls = []
    async def search(*args, **kwargs):
        calls.append("provider")
        return [], SimpleNamespace(source="pubmed")
    monkeypatch.setattr(PubMedService, "search", search)
    result = await EBIngestionService(db).ingest_for_specialty("cardiology")
    assert calls == [], "Notification scheduler must not be an alternate source access bypass"
    assert result["status"] == "blocked_permission" and result["ingested"] == 0
    assert result["code"] == "SOURCE_PERMISSION_REQUIRED"


async def test_unscoped_low_level_transport_cannot_bypass_background_admission():
    from app.features.plan_generation.infrastructure.retrieval_permissions import bounded_source_request
    from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError
    calls = []
    async def fetch():
        calls.append("provider")
        return object()
    with pytest.raises(PermissionAuthorityError):
        await bounded_source_request("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi", fetch)
    assert calls == []
