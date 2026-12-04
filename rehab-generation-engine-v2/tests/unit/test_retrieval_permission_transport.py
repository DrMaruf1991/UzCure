"""Actual current grants must bound a provider request, including empty answers."""

import asyncio
from datetime import datetime, timedelta, timezone
import httpx
import pytest

from app.db.rls_session import set_current_user, reset_current_user
from app.features.plan_generation.infrastructure.evidence_retriever import build_evidence_retriever
from app.features.plan_generation.infrastructure.retrieval_permissions import PUBMED_SEARCH
from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError
from app.services.rehab.pubmed_service import _aget_with_retry, SearchAuditRecord
from tests.unit.retrieval_permission_fixture import retrieval_authority_store as _store
from tests.unit.test_retrieval_permission_consumers import grant_identity, source_use

retrieval_authority_store = _store


@pytest.mark.parametrize("expires_during_request", [False, True])
async def test_actual_permission_deadline_bounds_the_ncbi_transport(
    retrieval_authority_store, monkeypatch, expires_during_request,
):
    import app.services.rehab.ncbi_rate_limiter as pacing
    db, repo = retrieval_authority_store
    expiry = datetime.now(timezone.utc) + timedelta(seconds=1 if expires_during_request else 60)
    grant_identity(db, repo, PUBMED_SEARCH, expires_at=expiry)
    calls, cancelled = [], []
    class Limiter:
        async def acquire_async(self, **kwargs):
            return None
    class Client:
        async def get(self, url, **kwargs):
            calls.append(url)
            try:
                await asyncio.sleep(1.2 if expires_during_request else 0)
            except asyncio.CancelledError:
                cancelled.append(True)
                raise
            return httpx.Response(200, json={"esearchresult":{"idlist":[]}})
    class Service:
        async def search(self, condition, intervention, **kwargs):
            await _aget_with_retry(Client(), "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi", params={})
            return [], SearchAuditRecord(condition, intervention, "synthetic", source="pubmed_live_empty")
    monkeypatch.setattr(pacing, "get_ncbi_rate_limiter", lambda: Limiter())
    token = set_current_user(2)
    try:
        retriever = build_evidence_retriever(permission_use=source_use(db))
        if expires_during_request:
            with pytest.raises(PermissionAuthorityError):
                await retriever._shared_pubmed_search(Service(), "synthetic", "task")
            assert cancelled == [True], "Transport must stop at the actual authority deadline"
        else:
            answer = await retriever._shared_pubmed_search(Service(), "synthetic", "task")
            assert answer[0] == [] and not cancelled
        assert len(calls) == 1
    finally:
        reset_current_user(token)


async def test_pubmed_service_does_not_translate_permission_denial_to_source_failure(monkeypatch):
    import app.services.rehab.pubmed_service as service
    async def denied(*args, **kwargs):
        raise PermissionAuthorityError("synthetic expired source authority")
    monkeypatch.setattr(service, "_aget_with_retry", denied)
    with pytest.raises(PermissionAuthorityError):
        await service.PubMedService().search("synthetic disease", "rehabilitation")


async def test_label_service_does_not_translate_permission_denial_to_empty_answer():
    from app.features.plan_generation.infrastructure.drug_label_source import OpenFDADrugLabelSource
    async def denied(*args, **kwargs):
        raise PermissionAuthorityError("synthetic expired source authority")
    with pytest.raises(PermissionAuthorityError):
        await OpenFDADrugLabelSource(transport=denied).lookup(["synthetic drug"])
