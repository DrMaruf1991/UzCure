import json
import pytest
from urllib.parse import parse_qs, urlsplit

from app.features.plan_generation.application.registry_assets import AssetRequest
from tests.fixture_schema import copy_tables


@pytest.fixture
def permitted_sources(monkeypatch):
    """Actual synthetic grants; parser fixtures still replace every transport.

    Read the deterministic fixture bytes once before the measured dispatch.
    Tests clear their transport counters after setup, so assertions count only
    the adapter's actual requests. This never authorizes a runtime source.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool
    from app.db.rls_session import set_current_user, reset_current_user
    from app.features.plan_generation.infrastructure.retrieval_permissions import PMC_SEARCH, SourceIdentity
    from tests.unit import test_source_permission_repository as persistence
    from tests.unit.test_retrieval_permission_consumers import grant_identity, source_use
    monkeypatch.setattr(persistence, "create_engine", lambda *_: create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    ))
    fixture = persistence.store.__wrapped__()
    db, repo = next(fixture)
    identities = (PMC_SEARCH, SourceIdentity(
        "ncbi_pmc", "oai-source-document", "PMC123", "oai-pmc/1",
        "https://pmc.ncbi.nlm.nih.gov/api/oai/v1/mh/?verb=GetRecord&identifier=oai%3Apubmedcentral.nih.gov%3A123&metadataPrefix=pmc",
    ))
    def reviewed(fetch):
        token = set_current_user(1)
        try:
            for identity in identities:
                try:
                    body = fetch(identity.source_url, float("inf"))
                except TimeoutError:
                    body = None
                grant_identity(db, repo, identity, body)
        finally:
            reset_current_user(token)
        return source_use(db)
    token = set_current_user(2)
    try:
        yield reviewed
    finally:
        reset_current_user(token)
        try:
            next(fixture)
        except StopIteration:
            pass


async def test_default_discovery_has_real_public_sources_not_an_unconfigured_catalogue(monkeypatch):
    from app.features.plan_generation.infrastructure import asset_discovery as module
    seen = []
    async def public(self, requests):
        seen.extend(requests)
        return []
    provider = getattr(module, "PublicAssetDiscovery", None)
    assert provider is not None, "default production lookup must have an operational public source adapter"
    monkeypatch.setattr(provider, "lookup_assets", public)
    async def internal(requests):
        return {}
    # REWRITTEN for V3: a VIDEO request no longer reaches any external adapter
    # (owner: automated external video search disabled); the public adapter
    # stays operational for exercise/instruction source documents.
    await module.lookup_assets_with_internal_first(
        [AssetRequest("video", "EX1", "Sit to stand"), AssetRequest("instruction", "EX1", "Sit to stand", "en")],
        internal_read=internal)
    assert [r.asset_type for r in seen] == ["instruction"]


# REMOVED for V3: test_video_metadata_is_quarantined_and_query_is_exact_public_identity
# pinned the Wikimedia Commons video search, which the owner disabled
# (2026-10-11; staging: 10/10 BLOCKED_PERMISSION, 0 requests). Its replacement
# invariant is tests/unit/test_no_automated_external_video_search.py.


@pytest.mark.parametrize("id_type", ["pmc", "pmcid"])
async def test_pmc_article_is_source_document_not_a_validated_instruction_or_translation(id_type, permitted_sources):
    from app.features.plan_generation.infrastructure.public_asset_discovery import PublicAssetDiscovery
    urls = []
    def fetch(url, deadline):
        urls.append(url)
        if "esearch" in url:
            return b'{"esearchresult":{"idlist":["123"],"count":"1"}}'
        return b'''<OAI-PMH><GetRecord><record><metadata><article xml:lang="en"><front><article-meta>
        <article-id pub-id-type="pmc">123</article-id><title-group><article-title>Source paper</article-title></title-group>
        <permissions><license><license-p>CC BY terms</license-p></license></permissions></article-meta></front>
        <body><p>Sit to stand was measured in this study.</p></body></article></metadata></record></GetRecord></OAI-PMH>'''.replace(b'pub-id-type="pmc"', f'pub-id-type="{id_type}"'.encode())
    requests = [AssetRequest("instruction", "EX1", "Sit to stand", language) for language in ("en", "ru")]
    authority = permitted_sources(fetch)
    urls.clear()
    receipts = await PublicAssetDiscovery(fetch=fetch, permission_use=authority).lookup_assets(requests)
    assert len(urls) == 2, "one search and source fetch shared across requested presentation languages"
    assert receipts[0].state == "SOURCE_DOCUMENTS_FOUND"
    assert receipts[1].state == "SOURCE_DOCUMENTS_FOUND_LOCALE_MISSING"
    assert all(a["candidate_role"] == "instruction_source_document" and "text" not in a for r in receipts for a in r.assets)
    assert receipts[1].assets[0]["source_language"] == "en"
    assert receipts[1].assets[0]["requested_language"] == "ru"


async def test_zero_outage_and_budget_exclusion_are_not_conflated(permitted_sources):
    from app.features.plan_generation.infrastructure.public_asset_discovery import PublicAssetDiscovery
    request = AssetRequest("exercise", "EX1", "No matching file")
    def fetch(*args):
        return b'{"esearchresult":{"idlist":[],"count":"0"}}'
    authority = permitted_sources(fetch)
    [zero] = await PublicAssetDiscovery(fetch=fetch, permission_use=authority).lookup_assets([request])
    assert zero.state == "NOT_FOUND"
    def down(*args):
        raise TimeoutError()
    [outage] = await PublicAssetDiscovery(fetch=down, permission_use=authority).lookup_assets([request])
    assert outage.state == "UNAVAILABLE"
    [excluded] = await PublicAssetDiscovery(fetch=down, seconds=0).lookup_assets([request])
    assert excluded.state == "NOT_SEARCHED_DEADLINE"


async def test_retracted_pmc_document_is_not_a_candidate(permitted_sources):
    from app.features.plan_generation.infrastructure.public_asset_discovery import PublicAssetDiscovery
    def fetch(url, deadline):
        if "esearch" in url:
            return b'{"esearchresult":{"idlist":["123"],"count":"1"}}'
        return b'<article article-type="retraction"><front><article-meta><article-id pub-id-type="pmc">123</article-id></article-meta></front></article>'
    [result] = await PublicAssetDiscovery(fetch=fetch, permission_use=permitted_sources(fetch)).lookup_assets([AssetRequest("instruction", "EX1", "Sit to stand", "en")])
    assert result.state == "SOURCE_RETRACTED"
    assert not result.assets


def test_untrusted_xml_cannot_expand_entities_or_fetch_a_dtd():
    from app.features.plan_generation.infrastructure.public_asset_discovery import _source_xml
    with pytest.raises(ValueError, match="xml_declaration"):
        _source_xml(b'<!DOCTYPE doc [<!ENTITY x "injected">]><article>&x;</article>')


async def test_provider_error_envelope_is_not_a_zero_hit_search(permitted_sources):
    from app.features.plan_generation.infrastructure.public_asset_discovery import PublicAssetDiscovery
    def fetch(*args):
        return b'{"message":"upstream unavailable"}'
    [result] = await PublicAssetDiscovery(fetch=fetch, permission_use=permitted_sources(fetch)).lookup_assets(
        [AssetRequest("exercise", "EX1", "Sit to stand")])
    assert result.state == "UNAVAILABLE"
    assert result.source_requests[0]["state"] == "HTTP_200"


async def test_changed_source_metadata_cannot_reuse_the_prior_content_review(permitted_sources):
    from app.features.plan_generation.infrastructure.public_asset_discovery import PublicAssetDiscovery
    authority = permitted_sources(lambda *args: b'{"esearchresult":{"idlist":[],"count":"0"}}')
    # Same operation, but different measured source response. Automated access
    # remains allowed; retaining an unreviewed response must not be called a hit.
    [result] = await PublicAssetDiscovery(
        permission_use=authority, fetch=lambda *args: b'{"esearchresult":{"idlist":[],"count":"0"},"changed":true}',
    ).lookup_assets([AssetRequest("exercise", "EX1", "Synthetic")])
    assert result.state == "BLOCKED_PERMISSION"
    assert not result.assets


def test_same_named_registry_video_is_reused_before_external_lookup():
    """REWRITTEN for V4 (staging: shared videos were exact-name matches over exercise_library,
    raw address included; 113 duplicated names). A namesake row is reused only through its
    REVIEWED association, offered as a candidate for preview, never as this exercise's video,
    and with no address."""
    from datetime import datetime, timezone
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from app.models.exercise_library import ExerciseLibrary
    from app.models.media_asset import ExerciseMediaAssociation, MediaAsset, asset_id_for
    from app.features.plan_generation.infrastructure.asset_discovery import shared_video_candidates
    engine = create_engine("sqlite://")
    from sqlalchemy import MetaData, ARRAY, JSON
    metadata = MetaData()
    for model in (ExerciseLibrary, MediaAsset, ExerciseMediaAssociation):
        copy_tables(metadata, model)
    for column in metadata.tables["exercise_library"].columns:
        if isinstance(column.type, ARRAY):
            column.type = JSON()
    metadata.create_all(engine)
    with Session(engine) as db:
        db.add(ExerciseLibrary(exercise_id="EX_OTHER", canonical_name="Sit to stand (stroke)", specialty="test",
            approval_status="approved", is_active=True, video_url="https://assets.example/demo.mp4",
            video_status="verified"))
        db.flush()
        sha = "c" * 64
        db.add(MediaAsset(id=asset_id_for(sha), content_sha256=sha, origin="registry_library",
                          created_at=datetime.now(timezone.utc)))
        db.flush()
        db.add(ExerciseMediaAssociation(exercise_id="EX_OTHER", exercise_version=1, asset_id=asset_id_for(sha),
                                        review_state="approved", created_at=datetime.now(timezone.utc)))
        db.commit()
        request = AssetRequest("video", "EX1", "Sit to stand")
        found = shared_video_candidates(db, [request])
        assert request.request_id in found
        asset = found[request.request_id][0]
        assert asset["source"] == "shared_internal_media"
        assert asset["source_registry_id"] == "EX_OTHER"
        assert asset["registry_id"] == "EX1"
        assert asset["association"] == "reviewed_for_namesake_exercise"
        assert asset["clinical_review_state"] == "UNREVIEWED_FOR_THIS_EXERCISE"
        assert "source_url" not in asset
    engine.dispose()


async def test_asset_checkpoint_replay_preserves_physical_source_attempts_without_fetching_again(monkeypatch, permitted_sources):
    from copy import deepcopy
    from app.features.plan_generation.infrastructure.candidate_checkpoint import CheckpointExerciseRepo
    from app.features.plan_generation.infrastructure.public_asset_discovery import PublicAssetDiscovery
    from app.features.plan_generation.application import registry_assets
    fetched = []
    def fetch(url, deadline):
        fetched.append(url)
        return b'{"esearchresult":{"idlist":[],"count":"0"}}'
    class Store:
        def __init__(self):
            self.entries = {}
        async def read(self, key):
            return deepcopy(self.entries.get(key))
        async def write(self, key, value):
            self.entries[key] = deepcopy(value)
    checkpoint = Store()
    authority = permitted_sources(fetch)
    fetched.clear()
    repo = CheckpointExerciseRepo(PublicAssetDiscovery(fetch=fetch, permission_use=authority), checkpoint)
    requests = [AssetRequest("exercise", "EX1", "Sit to stand")]
    original = await repo.lookup_assets(requests)
    replay = await repo.lookup_assets(requests)
    assert len(fetched) == 1
    assert replay == original
    assert replay[0].source_requests[0]["attempt_id"] == original[0].source_requests[0]["attempt_id"]
    monkeypatch.setattr(registry_assets, "ASSET_DISCOVERY_CONTRACT_VERSION", "changed-source-contract")
    revised = await repo.lookup_assets(requests)
    assert len(fetched) == 2
    assert revised[0].source_requests[0]["attempt_id"] != original[0].source_requests[0]["attempt_id"]


def test_asset_source_contract_change_invalidates_final_plan_reuse(monkeypatch):
    from app.features.plan_generation.infrastructure.candidate_checkpoint import candidate_contract_hash
    from app.features.plan_generation.application import registry_assets
    before = candidate_contract_hash()
    monkeypatch.setattr(registry_assets, "ASSET_DISCOVERY_CONTRACT_VERSION", "changed-source-contract")
    assert candidate_contract_hash() != before


async def test_group_budget_reports_every_excluded_request_without_claiming_absence(permitted_sources):
    from app.features.plan_generation.infrastructure.public_asset_discovery import PublicAssetDiscovery
    fetched = []
    def fetch(url, deadline):
        fetched.append(url)
        return b'{"esearchresult":{"idlist":[],"count":"0"}}'
    requests = [AssetRequest("exercise", f"EX{i}", f"Public identity {i}") for i in range(5)]
    authority = permitted_sources(fetch)
    fetched.clear()
    results = await PublicAssetDiscovery(fetch=fetch, permission_use=authority).lookup_assets(requests)
    assert len(results) == 5 and len(fetched) == 3
    assert [r.state for r in results] == ["NOT_FOUND"] * 3 + ["NOT_SEARCHED_BUDGET"] * 2
    assert all(not r.source_requests for r in results[3:])
