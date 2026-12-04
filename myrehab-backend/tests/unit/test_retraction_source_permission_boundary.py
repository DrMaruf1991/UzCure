"""Unsupported background authority cannot become a verified-zero retraction scan."""
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.endpoints import retraction_api as api
from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError
from app.services.rehab import retraction_watchdog as module


class ScanSession:
    def __init__(self):
        self.existing = SimpleNamespace(pmid="87654321", status="SUSPENDED", impacted_exercise_ids=["old-ex"])
        self.writes = []
        self.closed = False

    def query(self, *_):
        return self

    def filter(self, *_):
        return self

    def all(self):
        return []

    def commit(self):
        pass

    def add(self, entry):
        self.writes.append(entry)

    def close(self):
        self.closed = True


@pytest.fixture
def scan_transport(monkeypatch):
    calls = []

    def reply(request):
        calls.append(request.url.path)
        return httpx.Response(200, json={"result": {"12345678": {
            "title": "Synthetic unretracted article", "pubtype": ["Clinical Trial"],
        }}})

    # Replace this module's client only; never change shared httpx transport.
    monkeypatch.setattr(module, "httpx", SimpleNamespace(
        AsyncClient=lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(reply), **kw),
        TimeoutException=httpx.TimeoutException,
    ))
    from app.services.rehab import ncbi_rate_limiter

    class Limiter:
        async def acquire_async(self):
            pass

    monkeypatch.setattr(ncbi_rate_limiter, "get_ncbi_rate_limiter", lambda: Limiter())
    monkeypatch.setattr(module.RetractionWatchdog, "_extract_all_pmids", lambda self: {
        "12345678": [{"type": "exercise", "id": "new-ex"}],
    })
    return calls


@pytest.mark.asyncio
@pytest.mark.parametrize("direct", [False, True])
async def test_scan_refusal_precedes_http_and_preserves_suspensions(scan_transport, direct):
    db = ScanSession()
    watchdog = module.RetractionWatchdog(db)
    with pytest.raises(PermissionAuthorityError, match="SOURCE_PERMISSION_REQUIRED"):
        if direct:
            await watchdog._check_pubmed_retractions(["12345678"])
        else:
            await watchdog.run_full_scan()
    assert scan_transport == []
    assert watchdog._stats["pmids_checked"] == 0
    assert db.writes == []
    assert (db.existing.status, db.existing.impacted_exercise_ids) == ("SUSPENDED", ["old-ex"])


def test_scan_http_reports_blocked_not_complete(scan_transport):
    app = FastAPI()
    app.include_router(api.router)
    db = ScanSession()
    app.dependency_overrides[api.get_db] = lambda: db
    route = next(r for r in api.router.routes if r.endpoint is api.trigger_scan)
    auth = next(d.call for d in route.dependant.dependencies if d.name == "current_user")
    app.dependency_overrides[auth] = lambda: SimpleNamespace(id=7, role="admin")
    with TestClient(app) as client:
        response = client.post("/scan")
    assert response.status_code == 403, response.text
    assert response.json() == {"detail": {
        "code": "SOURCE_PERMISSION_REQUIRED",
        "message": "Retraction scan requires reviewed service authority; existing suspensions remain in force.",
    }}
    assert scan_transport == []
    assert db.writes == []
    assert db.existing.status == "SUSPENDED"


@pytest.mark.asyncio
async def test_scheduler_propagates_blocked_scan_instead_of_success(scan_transport, monkeypatch, caplog):
    from app.services import background_scheduler

    db = ScanSession()
    monkeypatch.setattr(background_scheduler, "SessionLocal", lambda: db)
    with pytest.raises(PermissionAuthorityError, match="SOURCE_PERMISSION_REQUIRED"):
        await background_scheduler.retraction_watchdog_job()
    assert db.closed
    assert scan_transport == []
    assert db.writes == []
    assert "SOURCE_PERMISSION_REQUIRED" in caplog.text
    assert "Retraction scan:" not in caplog.text


@pytest.mark.asyncio
async def test_existing_parser_remains_executable_behind_unit_only_admission(scan_transport, monkeypatch):
    # Characterize dormant parsing; this seam is NOT proof of service grants.
    monkeypatch.setattr(module, "require_background_source_authority", lambda: None)
    watchdog = module.RetractionWatchdog(ScanSession())
    assert await watchdog._check_pubmed_retractions(["12345678"]) == {}
    assert scan_transport == ["/entrez/eutils/esummary.fcgi"]
    assert watchdog._stats["pmids_checked"] == 1


@pytest.mark.asyncio
async def test_permission_refusal_keeps_real_postgres_retraction_history():
    from datetime import datetime, timezone
    from uuid import uuid4

    from sqlalchemy.orm import Session
    from app.db.database import engine
    from app.models.evidence_retraction_log import EvidenceRetractionLog

    if engine.dialect.name != "postgresql":
        pytest.skip("Real PostgreSQL ARRAY-backed retraction history required")
    with engine.connect() as connection:
        transaction = connection.begin()
        with Session(bind=connection) as db:
            row = EvidenceRetractionLog(
                pmid="test-" + uuid4().hex[:14], title="Synthetic historical suspension",
                retraction_date=datetime.now(timezone.utc), retraction_source="manual",
                status="SUSPENDED", impacted_exercise_ids=["synthetic-ex"],
                review_notes="Original review remains intact",
            )
            db.add(row)
            db.flush()
            identity = row.id
            with pytest.raises(PermissionAuthorityError, match="SOURCE_PERMISSION_REQUIRED"):
                await module.RetractionWatchdog(db).run_full_scan()
            db.expire_all()
            stored = db.get(EvidenceRetractionLog, identity)
            assert stored.status == "SUSPENDED"
            assert stored.impacted_exercise_ids == ["synthetic-ex"]
            assert stored.review_notes == "Original review remains intact"
            assert "synthetic-ex" in module.RetractionWatchdog.get_suspended_exercise_ids(db)
        transaction.rollback()
