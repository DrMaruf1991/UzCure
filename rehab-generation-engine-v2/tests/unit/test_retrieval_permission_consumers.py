"""Missing source authority is not a cache hit or a successful external search."""

import pytest
from datetime import datetime, timedelta, timezone
from sqlalchemy.orm import Session

from app.db.rls_session import set_current_user, reset_current_user
from app.features.plan_generation.domain.source_permissions import UsageContext, GrantScope
from app.features.plan_generation.infrastructure.retrieval_permissions import (
    PlanSourceUse, evidence_identity, PMC_SEARCH, ACCESS,
)
from tests.unit.test_source_permission_repository import draft

from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError
from app.models.evidence_cache import EvidenceCache
from app.services import cached_evidence_store as cache
from tests.unit.test_source_permission_repository import store as permission_store
from tests.fixture_schema import create_tables

store = permission_store

RECORD = {"pmid": "123", "url": "https://pubmed.ncbi.nlm.nih.gov/123/",
          "title": "Synthetic source", "abstract": "Synthetic source passage."}
CONTEXT = UsageContext(clinic_id=1, patient_id=10, job_id="job-1", plan_revision=0)


def grant_identity(db, repo, identity, content=None, *, expired=False, expires_at=None):
    request = identity.request(CONTEXT, ACCESS, content=content)
    now = datetime.now(timezone.utc)
    issued = []
    for layer in ("source", "resource"):
        scope = GrantScope(source_id=identity.source_id, dataset_id=identity.dataset_id,
                           **({k: getattr(request, k) for k in (
                               "resource_id", "resource_version", "source_uri_sha256", "content_sha256",
                           )} if layer == "resource" else {}))
        proposal = draft(layer).model_copy(update={
            "scope": scope, "valid_from": now - timedelta(days=2),
            "expires_at": expires_at or now + timedelta(days=-1 if expired else 1),
        })
        resource = repo.create_resource(scope, public=True)
        issued.append(repo.issue(resource.id, proposal))
    db.commit()
    return issued


def source_use(db, *, context=CONTEXT, worker_attempt=None):
    return PlanSourceUse(context, lambda: Session(db.get_bind()), worker_attempt)


def seed_cache(db):
    create_tables(db.get_bind(), EvidenceCache)
    cache.store_evidence_rows(db, "synthetic", "task", [RECORD])
    with cache._l1_lock:
        cache._l1_cache.clear()


def test_explicit_current_grants_allow_cache_then_revocation_blocks_warm_reuse(store):
    db, repo = store
    seed_cache(db)
    identity, content = evidence_identity(RECORD)
    issued = grant_identity(db, repo, identity, content)
    token = set_current_user(2)
    try:
        assert cache.get_cached_evidence(db, "synthetic", "task", permission_use=source_use(db))["results"] == [RECORD]
    finally:
        reset_current_user(token)
    db.rollback()
    repo.revoke(issued[-1].grant_id, expected_revision=1, reason_reference="synthetic-withdrawal")
    db.commit()
    token = set_current_user(2)
    try:
        with pytest.raises(PermissionAuthorityError):
            cache.get_cached_evidence(db, "synthetic", "task", permission_use=source_use(db))
    finally:
        reset_current_user(token)


@pytest.mark.parametrize("failure", ["expired", "changed_bytes", "different_patient", "different_clinic", "stale_revision"])
def test_cache_denial_remains_permission_denial_and_never_a_miss(store, failure):
    db, repo = store
    seed_cache(db)
    identity, content = evidence_identity(RECORD)
    grant_identity(db, repo, identity, b"other bytes" if failure == "changed_bytes" else content,
                   expired=failure == "expired")
    changes = {"different_patient": {"patient_id": 11}, "different_clinic": {"clinic_id": 2},
               "stale_revision": {"plan_revision": 1}}.get(failure, {})
    token = set_current_user(2)
    try:
        with pytest.raises(PermissionAuthorityError):
            cache.get_cached_evidence(db, "synthetic", "task",
                                      permission_use=source_use(db, context=CONTEXT.model_copy(update=changes)))
    finally:
        reset_current_user(token)


def test_explicit_source_operation_admission_can_search_without_inventing_content_rights(store):
    import time
    from app.features.plan_generation.application.registry_assets import AssetRequest
    from app.features.plan_generation.infrastructure.public_asset_discovery import PublicAssetDiscovery
    db, repo = store
    body = b'{"esearchresult":{"idlist":[],"count":"0"}}'
    grant_identity(db, repo, PMC_SEARCH, body)
    requests = []
    token = set_current_user(2)
    try:
        result = PublicAssetDiscovery(
            permission_use=source_use(db),
            fetch=lambda url, deadline: requests.append(url) or body,
        )._lookup(AssetRequest("instruction", "synthetic", "Synthetic source", "ru"), time.monotonic() + 5)
        assert result.state == "NOT_FOUND" and len(requests) == 1
    finally:
        reset_current_user(token)


def test_existing_source_cache_requires_current_use_authority(store):
    db, _ = store
    create_tables(db.get_bind(), EvidenceCache)
    cache.store_evidence_rows(db, "synthetic", "task", [{
        "pmid": "123", "url": "https://pubmed.ncbi.nlm.nih.gov/123/",
        "title": "Synthetic source", "abstract": "Synthetic source passage.",
    }])
    with pytest.raises(PermissionAuthorityError):
        cache.get_cached_evidence(db, "synthetic", "task")


async def test_default_source_discovery_requires_recorded_admission(monkeypatch):
    from app.features.plan_generation.application.registry_assets import AssetRequest
    from app.features.plan_generation.infrastructure.public_asset_discovery import PublicAssetDiscovery

    requests = []
    def fetch(url, deadline):
        requests.append(url)
        return b'{"esearchresult":{"idlist":[],"count":"0"}}'
    result = await PublicAssetDiscovery(fetch=fetch).lookup_assets([
        AssetRequest("instruction", "synthetic", "Synthetic source", "ru"),
    ])
    assert not requests, "Unknown authority must be refused before provider dispatch"
    assert result[0].state == "BLOCKED_PERMISSION"


async def test_permission_denial_cannot_fall_through_to_a_live_search():
    from app.features.plan_generation.application.ports import EvidenceQuery
    from app.features.plan_generation.infrastructure.evidence_retriever import PubMedEvidenceRetriever
    calls = []
    async def denied(*args):
        raise PermissionAuthorityError("synthetic revoked authority")
    class Retriever(PubMedEvidenceRetriever):
        async def _search_pubmed(self, *args):
            calls.append("provider")
            return []
    with pytest.raises(PermissionAuthorityError):
        await Retriever(cache_lookup=denied)._retrieve_for(EvidenceQuery(condition="synthetic disease"))
    assert calls == []


@pytest.mark.parametrize("claim", ["live", "attempt_changed", "lease_lost", "different_worker", "stopped"])
def test_retrieval_use_fences_the_actual_worker_claim(store, claim):
    from sqlalchemy import text
    from app.features.plan_generation.jobs.identity import get_worker_id
    db, repo = store
    grant_identity(db, repo, PMC_SEARCH)
    db.execute(text("UPDATE plan_generation_jobs SET status=:status, worker_id=:worker, "
                    "heartbeat_at=:heartbeat, attempt_count=:attempt"), {
        "status": "succeeded" if claim == "stopped" else "running",
        "worker": "different" if claim == "different_worker" else get_worker_id(),
        "heartbeat": datetime.now(timezone.utc) - timedelta(seconds=600 if claim == "lease_lost" else 0),
        "attempt": 2 if claim == "attempt_changed" else 1,
    })
    db.commit()
    token = set_current_user(None)
    try:
        authority = source_use(db, worker_attempt=1)
        if claim == "live":
            assert authority.check(PMC_SEARCH, ACCESS).state == "allowed"
        else:
            with pytest.raises(PermissionAuthorityError, match="worker claim"):
                authority.check(PMC_SEARCH, ACCESS)
    finally:
        reset_current_user(token)


async def test_checkpoint_replay_rechecks_current_authority_before_returning_articles():
    from dataclasses import asdict
    from app.features.plan_generation.application.ports import EvidenceArticle, EvidenceQuery
    from app.features.plan_generation.infrastructure.candidate_checkpoint import CheckpointEvidenceRetriever
    calls = []
    article = EvidenceArticle("123", "Synthetic", "", "", "https://pubmed.ncbi.nlm.nih.gov/123/",
                              passage="Synthetic passage")
    class Checkpoint:
        async def read(self, key):
            return {"articles": [asdict(article)], "audit": []}
    class Inner:
        async def authorize_articles(self, articles, *, storage=False):
            calls.append("current-authority")
            raise PermissionAuthorityError("synthetic revocation")
    with pytest.raises(PermissionAuthorityError):
        await CheckpointEvidenceRetriever(Inner(), Checkpoint()).retrieve(EvidenceQuery("synthetic"))
    assert calls == ["current-authority"]


async def test_production_composition_without_context_never_dispatches(monkeypatch):
    from app.features.plan_generation.application.ports import EvidenceQuery
    from app.features.plan_generation.infrastructure import evidence_retriever as module
    calls = []
    async def search(self, *args):
        calls.append("provider")
        return []
    monkeypatch.setattr(module, "_fixture_answered_stack", lambda: False)
    monkeypatch.setattr(module.PubMedEvidenceRetriever, "_search_pubmed", search)
    with pytest.raises(PermissionAuthorityError):
        await module.build_evidence_retriever().retrieve(EvidenceQuery("synthetic disease"))
    assert not calls


async def test_asset_checkpoint_replay_rechecks_current_receipt_authority():
    from app.features.plan_generation.application.registry_assets import AssetLookup, AssetRequest
    from app.features.plan_generation.infrastructure.candidate_checkpoint import CheckpointExerciseRepo
    class Checkpoint:
        async def read(self, key):
            return {"receipts": [AssetLookup("synthetic", "DISCOVERED_UNREVIEWED", "public_asset_sources").to_dict()]}
    class Inner:
        async def authorize_asset_receipts(self, receipts):
            raise PermissionAuthorityError("synthetic revoked receipt")
    with pytest.raises(PermissionAuthorityError):
        await CheckpointExerciseRepo(Inner(), Checkpoint()).lookup_assets([AssetRequest("video", "EX1", "Synthetic")])


@pytest.mark.parametrize("change", ["none", "revoke", "unknown_receipt", "different_bytes", "different_revision"])
def test_replay_requires_a_real_receipt_and_current_measured_rights(store, change):
    import copy
    import hashlib
    from app.features.plan_generation.infrastructure.retrieval_permissions import STORAGE
    db, repo = store
    body = b"synthetic response bytes"
    grants = grant_identity(db, repo, PMC_SEARCH, body)
    token = set_current_user(2)
    try:
        authority = source_use(db)
        _, receipt = authority.check_with_receipt(PMC_SEARCH, STORAGE, content=body)
    finally:
        reset_current_user(token)

    if change == "revoke":
        repo.revoke(grants[-1].grant_id, expected_revision=1, reason_reference="synthetic withdrawal")
        db.commit()
    receipt = copy.deepcopy(receipt)
    if change == "unknown_receipt":
        receipt["operation_key"] = "unrecorded"
    if change == "different_revision":
        authority = source_use(db, context=CONTEXT.model_copy(update={"plan_revision": 1}))
    digest = hashlib.sha256(b"different" if change == "different_bytes" else body).hexdigest()
    token = set_current_user(2)
    try:
        if change == "none":
            assert authority.recheck_response(receipt, content_sha256=digest).state == "allowed"
        else:
            with pytest.raises(PermissionAuthorityError):
                authority.recheck_response(receipt, content_sha256=digest)
    finally:
        reset_current_user(token)


def test_replay_records_the_new_grant_revision_it_actually_uses(store):
    import hashlib
    from app.features.plan_generation.infrastructure.retrieval_permissions import STORAGE
    from app.models.source_permission import SourcePermissionGrant, SourcePermissionDependency
    db, repo = store
    body = b"synthetic reviewed response"
    grants = grant_identity(db, repo, PMC_SEARCH, body)
    token = set_current_user(2)
    try:
        _, receipt = source_use(db).check_with_receipt(PMC_SEARCH, STORAGE, content=body)
    finally:
        reset_current_user(token)
    head = db.get(SourcePermissionGrant, grants[-1].grant_id)
    prior = grants[-1]
    repo.issue(head.resource_id, draft().model_copy(update={
        "scope":prior.scope, "valid_from":prior.valid_from, "expires_at":prior.expires_at,
    }), grant_id=prior.grant_id, expected_revision=1)
    db.commit()
    token = set_current_user(2)
    try:
        source_use(db).recheck_response(receipt, content_sha256=hashlib.sha256(body).hexdigest())
    finally:
        reset_current_user(token)
    assert db.query(SourcePermissionDependency).filter_by(grant_id=prior.grant_id, grant_revision=2).count() == 1
