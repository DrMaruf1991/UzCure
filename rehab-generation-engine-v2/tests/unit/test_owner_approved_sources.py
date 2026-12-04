"""The owner's approved evidence sources reach the real retriever, and nothing else does.

Root (staging job 05d9d0e9, 2026-10-09): engine e95251c made PubMed/openFDA
require registry authority, v1200 created empty tables, and the evaluator
demanded a content-bound grant per record, which no one can issue before a
search returns. With 0 grants every case held on SOURCE_PERMISSION_REQUIRED.

The owner's decision is recorded exactly as migration v1210 records it (its
own function, on the real models), then checked through PlanSourceUse, the
same boundary the evidence retriever uses. HTTP is mocked; no paid call.
"""

import asyncio
import importlib.util
import json
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from app.db.rls_session import reset_current_user, set_current_user
from app.features.plan_generation.domain.source_permissions import (
    ActionPermission, AuthorityEvidence, GrantScope, PermissionAction, PermissionObligations,
)
from app.features.plan_generation.infrastructure import retrieval_permissions as rp
from app.features.plan_generation.infrastructure.retrieval_permissions import (
    ACCESS, GROUNDING, STORAGE, OPENFDA_LABEL_SEARCH, PMC_SEARCH,
    PUBMED_CURRENT_TYPES, PUBMED_SEARCH, SourceIdentity, evidence_identity,
)
from app.features.plan_generation.infrastructure.source_permission_repo import (
    PermissionAuthorityError, PermissionDraft, SourcePermissionRepository,
)
from app.features.plan_generation.source_grants import owner_approved
from app.models.source_permission import SourcePermissionRevision
from tests.unit.test_retrieval_permission_consumers import CONTEXT, source_use
from tests.unit.test_source_permission_repository import store  # noqa: F401

APPROVED_ADAPTERS = (PUBMED_SEARCH, PUBMED_CURRENT_TYPES, OPENFDA_LABEL_SEARCH)
# Every other adapter the pipeline admits needs its own owner decision first.
# The Wikimedia Commons video adapter was removed (V3, owner: no automated external video search).
NOT_AUTHORIZED = (PMC_SEARCH,)
PUBMED_RECORD = {"pmid": "123", "url": "https://pubmed.ncbi.nlm.nih.gov/123/",
                 "title": "Synthetic", "abstract": "Synthetic passage."}
LABEL_RECORD = {"pmid": "fdalabel:1111aaaa-2222-3333-4444-555566667777:v7:drug_interactions",
                "url": "https://dailymed.nlm.nih.gov/dailymed/lookup.cfm?setid=1111aaaa-2222-3333-4444-555566667777",
                "title": "Warfarin label", "abstract": "Synthetic interaction text."}


def migration():
    path = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "v1210_owner_approved_sources.py"
    spec = importlib.util.spec_from_file_location("v1210_owner_approved_sources", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def record_owner_decision(db):
    migration()._record_owner_decision(db.connection())
    db.commit()


def as_doctor(fn):
    token = set_current_user(2)
    try:
        return fn()
    finally:
        reset_current_user(token)


def refused(fn):
    """The refusal's machine reason codes (the operator diagnostic)."""
    with pytest.raises(PermissionAuthorityError) as error:
        as_doctor(fn)
    return error.value.permission_diagnostic


def check_record(db, record, actions):
    identity, content = evidence_identity(record)
    return source_use(db).check(identity, actions, content=content)


def test_without_the_owner_decision_every_approved_source_is_refused(store):  # noqa: F811
    """RED reproduction of the live state: 0 rows refuse access and evidence use."""
    db, _ = store
    for identity in APPROVED_ADAPTERS:
        assert "source_permission_missing" in refused(lambda: source_use(db).check(identity, ACCESS))["reasons"]
    assert "source_permission_missing" in refused(lambda: check_record(db, PUBMED_RECORD, GROUNDING))["reasons"]


def test_the_owner_decision_admits_exactly_the_approved_sources(store):  # noqa: F811
    db, _ = store
    record_owner_decision(db)
    for identity in APPROVED_ADAPTERS:
        assert as_doctor(lambda: source_use(db).check(identity, ACCESS)).state == "allowed"
    for record in (PUBMED_RECORD, LABEL_RECORD):
        for actions in (GROUNDING, STORAGE):
            assert as_doctor(lambda: check_record(db, record, actions)).state == "allowed"
    for identity in NOT_AUTHORIZED:
        assert "source_permission_missing" in refused(lambda: source_use(db).check(identity, ACCESS))["reasons"]


def test_recording_the_decision_twice_changes_nothing(store):  # noqa: F811
    db, _ = store
    record_owner_decision(db)
    before = db.query(SourcePermissionRevision).count()
    record_owner_decision(db)
    assert db.query(SourcePermissionRevision).count() == before == len(owner_approved.owner_rows())


def test_a_dataset_rule_never_covers_access_translation_or_an_unaddressed_record(store):  # noqa: F811
    db, _ = store
    record_owner_decision(db)
    identity, content = evidence_identity(PUBMED_RECORD)
    # Fetching a record is access, not use: the dataset rule allows only use.
    assert refused(lambda: source_use(db).check(identity, ACCESS, content=content))["reasons"]
    translate = frozenset({PermissionAction.TRANSLATION, PermissionAction.COMMERCIAL_USE})
    assert refused(lambda: source_use(db).check(identity, translate, content=content))["reasons"]
    # A record whose identity is not its own bytes is never covered.
    unaddressed = SourceIdentity(identity.source_id, identity.dataset_id, identity.resource_id,
                                 "publisher-v1", identity.source_url)
    reasons = refused(lambda: source_use(db).check(unaddressed, GROUNDING, content=content))["reasons"]
    assert "dataset_rule_requires_content_address" in reasons
    # Bytes that differ from the identity's digest are not that record.
    reasons = refused(lambda: source_use(db).check(identity, GROUNDING, content=content + b" "))["reasons"]
    assert "dataset_rule_requires_content_address" in reasons


def test_revoking_the_owner_rule_stops_every_later_use_and_keeps_the_owner_as_reviewer(store):  # noqa: F811
    db, _ = store
    record_owner_decision(db)
    assert as_doctor(lambda: check_record(db, PUBMED_RECORD, GROUNDING)).state == "allowed"
    rule = next(g for _, s, g in owner_approved.owner_rows()
                if g.layer == "dataset_rule" and s.dataset_id == "evidence-record")
    admin = set_current_user(1)
    try:
        revoked = SourcePermissionRepository(db).revoke(
            rule.grant_id, expected_revision=1, reason_reference="owner revocation test")
        db.commit()
    finally:
        reset_current_user(admin)
    assert revoked.state == "revoked" and revoked.authority.reviewed_by == owner_approved.OWNER
    row = db.query(SourcePermissionRevision).filter_by(grant_id=rule.grant_id, revision=2).one()
    assert row.reviewed_by is None and row.recorded_by == 1
    assert "permission_revoked" in refused(lambda: check_record(db, PUBMED_RECORD, GROUNDING))["reasons"]
    # openFDA's rule is separate and unaffected.
    assert as_doctor(lambda: check_record(db, LABEL_RECORD, GROUNDING)).state == "allowed"


def test_no_session_can_author_an_owner_decision_or_a_dataset_rule():
    with pytest.raises(ValidationError):
        AuthorityEvidence(basis="owner_decision", evidence_reference="x", evidence_sha256="a" * 64,
                          reviewed_by="1", reviewed_at=owner_approved.DECIDED_AT)
    with pytest.raises(ValidationError):
        AuthorityEvidence(basis="reviewed_terms", evidence_reference="x", evidence_sha256="a" * 64,
                          reviewed_by=owner_approved.OWNER, reviewed_at=owner_approved.DECIDED_AT)
    with pytest.raises(ValidationError):
        PermissionDraft(layer="dataset_rule", scope=GrantScope(source_id="pmc", dataset_id="x"),
                        state="approved", valid_from=owner_approved.DECIDED_AT,
                        permissions=(ActionPermission(action=PermissionAction.AI_RAG, effect="allow"),),
                        obligations=PermissionObligations(allowed_use_scopes=frozenset({"plan"})),
                        reason_reference="x")
    with pytest.raises(ValidationError):
        PermissionDraft(layer="source", scope=GrantScope(source_id="pmc", dataset_id="x"),
                        state="approved", valid_from=owner_approved.DECIDED_AT,
                        permissions=(ActionPermission(action=PermissionAction.AI_RAG, effect="allow"),),
                        obligations=PermissionObligations(allowed_use_scopes=frozenset({"plan"})),
                        authority_basis="owner_decision", evidence_reference="x",
                        evidence_sha256="a" * 64, reason_reference="x")


def test_every_admitted_adapter_has_an_explicit_owner_decision():
    """A new external source can never ship silently: it must be approved or listed as not."""
    declared = {v for v in vars(rp).values() if isinstance(v, SourceIdentity)}
    approved = {(a[0], a[1], a[2]) for a in owner_approved.ADAPTERS}
    unapproved = {(i.source_id, i.dataset_id, i.resource_id) for i in NOT_AUTHORIZED}
    for identity in declared:
        key = (identity.source_id, identity.dataset_id, identity.resource_id)
        assert key in approved or key in unapproved, f"{key} has no owner decision"
    assert not approved & unapproved


def test_the_manifest_digest_is_the_recorded_evidence(store):  # noqa: F811
    db, _ = store
    record_owner_decision(db)
    digest = owner_approved.manifest_sha256()
    rows = db.query(SourcePermissionRevision).all()
    assert rows and all(r.authority_basis == "owner_decision" and r.evidence_sha256 == digest
                        and r.reviewed_by is None and r.recorded_by is None for r in rows)
    assert digest == owner_approved.manifest_sha256()  # deterministic
    json.dumps(owner_approved.manifest())  # serialisable as recorded


def test_the_openfda_lookup_returns_label_evidence_end_to_end(store, monkeypatch):  # noqa: F811
    """The live failure path: a medication case's drug-label lookup now completes."""
    db, _ = store
    record_owner_decision(db)

    async def inline(fn, *a, **k):
        return fn()
    import app.core.db_thread as db_thread
    monkeypatch.setattr(db_thread, "db_in_thread", inline)
    from app.features.plan_generation import settings as plan_settings
    real = plan_settings.get_plan_v2_settings()
    monkeypatch.setattr(plan_settings, "get_plan_v2_settings",
                        lambda: real.model_copy(update={"PLAN_V2_DRUG_LABEL_SOURCE_ENABLED": True}))
    label = {"results": [{
        "set_id": "1111aaaa-2222-3333-4444-555566667777", "version": "7", "effective_time": "20250101",
        "openfda": {"generic_name": ["WARFARIN"]},
        "drug_interactions": ["Synthetic interaction text."],
    }]}
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, json=label)
    real_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient",
                        lambda *a, **k: real_client(*a, **{**k, "transport": httpx.MockTransport(handler)}))
    from app.features.plan_generation.infrastructure.evidence_retriever import build_evidence_retriever
    retriever = build_evidence_retriever(None, permission_use=source_use(db))
    articles = as_doctor(lambda: asyncio.run(retriever._inner._label_source.lookup(["warfarin"])))
    assert len(calls) == 1 and calls[0].startswith(OPENFDA_LABEL_SEARCH.source_url)
    assert articles, "the approved openFDA lookup must return label evidence"


def test_an_admin_written_owner_approval_is_never_honoured(store):  # noqa: F811
    """Adversarial review (Codex #2): an admin DB session can insert revisions; a forged
    owner approval or a manifest mismatch must not authorize anything."""
    db, _ = store
    record_owner_decision(db)
    rule = next(g for _, s, g in owner_approved.owner_rows()
                if g.layer == "dataset_rule" and s.dataset_id == "evidence-record")
    row = db.query(SourcePermissionRevision).filter_by(grant_id=rule.grant_id, revision=1).one()
    for forged in ({"recorded_by": 1}, {"evidence_sha256": "f" * 64}):
        original = {k: getattr(row, k) for k in forged}
        db.query(SourcePermissionRevision).filter_by(grant_id=rule.grant_id, revision=1).update(forged)
        db.commit()
        assert refused(lambda: check_record(db, PUBMED_RECORD, GROUNDING)) is not None
        db.query(SourcePermissionRevision).filter_by(grant_id=rule.grant_id, revision=1).update(original)
        db.commit()
    assert as_doctor(lambda: check_record(db, PUBMED_RECORD, GROUNDING)).state == "allowed"


def test_a_revision_with_no_authority_and_no_user_is_rejected_by_the_database(store):  # noqa: F811
    """Adversarial review (Codex #5): the CHECK must not pass on NULLs."""
    from sqlalchemy.exc import IntegrityError
    db, _ = store
    record_owner_decision(db)
    grant = owner_approved.owner_rows()[0][2]
    db.add(SourcePermissionRevision(
        grant_id=grant.grant_id, revision=99, scope_key="public", clinic_id=None, snapshot={},
        authority_basis=None, evidence_reference=None, evidence_sha256=None,
        reviewed_by=None, recorded_by=None, reviewed_at=owner_approved.DECIDED_AT))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_the_live_manifest_equals_the_frozen_migration_copy():
    """DD-9 (Fable review): v1210 reads only its frozen copy. A changed decision in
    owner_approved.py without a new migration would make the reader refuse the
    recorded rows; this guard says so at test time instead."""
    frozen_path = Path(__file__).resolve().parents[2] / "alembic" / "frozen" / "owner_sources_20261009.py"
    spec = importlib.util.spec_from_file_location("owner_sources_20261009", frozen_path)
    frozen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(frozen)
    assert frozen.DIGEST == owner_approved.manifest_sha256()
    from app.features.plan_generation.domain.source_permissions import PermissionGrant
    # Compare parsed grants: set-valued fields serialise in hash-seed order.
    live = [(rid, scope.model_dump(mode="json", exclude={"context"}), g.model_copy(update={"authority": None}),
             g.authority.evidence_reference, g.authority.evidence_sha256)
            for rid, scope, g in owner_approved.owner_rows()]
    assert live == [(r["resource_id"], r["resource"], PermissionGrant.model_validate_json(json.dumps(r["snapshot"])),
                     r["evidence_reference"], r["evidence_sha256"]) for r in frozen.ROWS]
    code = (Path(__file__).resolve().parents[2] / "alembic" / "versions" /
            "v1210_owner_approved_sources.py").read_text(encoding="utf-8").split('"""', 2)[2]
    assert "source_grants" not in code  # the migration never imports the live decision
