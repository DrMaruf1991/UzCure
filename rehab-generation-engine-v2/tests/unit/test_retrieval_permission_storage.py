"""A reviewed grounding projection does not authorize extra stored source bytes."""

from dataclasses import asdict
import pytest
from sqlalchemy.orm import Session

from app.models.evidence_cache import EvidenceCache
from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError
from app.features.plan_generation.infrastructure.evidence_retriever import build_evidence_retriever
from tests.unit.retrieval_permission_fixture import retrieval_authority_store as _store, reviewed_evidence
from tests.unit.test_exact_pubmed_cache import result, identity
from tests.unit.test_retrieval_permission_consumers import grant_identity
from app.db.rls_session import set_current_user, reset_current_user
from app.features.plan_generation.infrastructure.retrieval_permissions import exact_answer_identity
from tests.fixture_schema import create_tables

retrieval_authority_store = _store


async def test_grounding_projection_grant_does_not_authorize_unreviewed_exact_cache_metadata(
    retrieval_authority_store, monkeypatch,
):
    import app.db.database as database
    db, _ = retrieval_authority_store
    create_tables(db.get_bind(), EvidenceCache)
    monkeypatch.setattr(database, "SessionLocal", lambda: Session(db.get_bind()))
    articles, audit = result()
    articles[0].authors = ["Synthetic additional source author"]
    with reviewed_evidence(retrieval_authority_store, [asdict(articles[0])]) as authority:
        retriever = build_evidence_retriever(db, write_through=True, permission_use=authority)
        with pytest.raises(PermissionAuthorityError):
            await retriever._exact_cache_store(identity(), articles, audit)
    assert db.query(EvidenceCache).count() == 0


@pytest.mark.parametrize("empty", [False, True])
async def test_exact_stored_representation_is_reusable_only_while_its_actual_grant_is_current(
    retrieval_authority_store, monkeypatch, empty,
):
    import app.db.database as database
    db, repo = retrieval_authority_store
    create_tables(db.get_bind(), EvidenceCache)
    monkeypatch.setattr(database, "SessionLocal", lambda: Session(db.get_bind()))
    articles, audit = result()
    if empty:
        articles = []
        audit.source = "pubmed_live_empty"
        audit.pmids_final = []
    source, content = exact_answer_identity(identity(), [asdict(a) for a in articles], asdict(audit))
    grants = grant_identity(db, repo, source, content)
    with reviewed_evidence(retrieval_authority_store, [asdict(a) for a in articles]) as authority:
        retriever = build_evidence_retriever(db, write_through=True, permission_use=authority)
        await retriever._exact_cache_store(identity(), articles, audit)
        answer = await retriever._exact_cache_lookup(identity())
        assert [a.pmid for a in answer[0]] == [a.pmid for a in articles]
        token = set_current_user(1)
        try:
            repo.revoke(grants[-1].grant_id, expected_revision=1, reason_reference="synthetic withdrawal")
            db.commit()
        finally:
            reset_current_user(token)
        with pytest.raises(PermissionAuthorityError):
            await retriever._exact_cache_lookup(identity())
    # Historical source evidence remains; the read boundary denies new reuse.
    assert db.query(EvidenceCache).count() == 1
