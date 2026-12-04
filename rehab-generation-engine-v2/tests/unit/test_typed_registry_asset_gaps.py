"""An absent instruction or video is not an absent clinical exercise."""
from dataclasses import replace

from app.features.plan_generation.application.pipeline import registry_binding
from tests.unit.test_the_registry_owns_its_instructions import ROW, _plan
from tests.fixture_schema import copy_tables


def detected_assets(row):
    planner = getattr(registry_binding, 'missing_registry_assets', lambda *a, **k: [])
    plan = _plan({'exercise_id': row.exercise_id, 'name': row.canonical_name,
                  'instructions': 'Model-authored fallback', 'need_id': 'need-1'})
    # Binding currently keeps the model fallback when stored instructions are
    # absent and silently treats the video as doctor-may-add.
    bound, ledger, _ = registry_binding.bind_media(plan, {row.exercise_id: row}, 'en')
    assert bound['phases'][0]['exercises'][0]['exercise_id'] == row.exercise_id
    # REWRITTEN for V2 (staging: 12 of 24 refused reviewed videos reached no gap): a video is missing only when its final binding is not deliverable, so the media stage passes bind_media's ledger.
    return planner(bound, {row.exercise_id: row}, languages=('en',), media_bindings=ledger)


def test_missing_instruction_has_its_own_asset_request():
    row = replace(ROW, instructions={}, video_status='not_required')
    assets = detected_assets(row)
    assert [item['asset_type'] for item in assets] == ['instruction']
    assert assets[0]['registry_id'] == ROW.exercise_id


def test_missing_video_does_not_retrieve_a_new_exercise_or_instruction():
    row = replace(ROW, video_url=None, video_status='unavailable', has_verified_video=False)
    assert [item['asset_type'] for item in detected_assets(row)] == ['video']


def test_an_unmet_exercise_need_is_withheld_as_an_exercise_need_never_as_an_asset():
    """The residual gap of a need no registry row fits is an EXERCISE need. Under
    the three-call contract no continuation searches for it (the gap's evidence
    query died with the continuation): it is withheld and named to the doctor as
    an unresolved exercise need, never turned into an instruction/video request."""
    from types import SimpleNamespace

    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.application.pipeline.registry_orchestration import (
        REGISTRY_GAP_EXERCISE_WITHHELD,
    )

    outcome = SimpleNamespace(registry_targeting={}, findings=[])
    probe = object.__new__(CandidatePipeline)
    probe._withhold_gaps(outcome, [{'need_id': 'need-1', 'reason': 'no_supported_external_exercise'}],
                         [{'need_id': 'need-1', 'query': 'task training'}])
    [finding] = outcome.findings
    assert finding['kind'] == REGISTRY_GAP_EXERCISE_WITHHELD
    assert finding['paths'] == ['need_decisions.need-1']
    assert finding['subjects'] == {'need_decisions.need-1': {'text': 'task training', 'source': 'registry'}}
    assert 'asset_requests' not in finding
    assert outcome.registry_targeting['gaps_withheld'] == [
        {'need_id': 'need-1', 'reason': 'no_supported_external_exercise'}]


def test_complete_internal_assets_need_no_lookup():
    row = replace(ROW, video_status='not_required')
    assert detected_assets(row) == []

async def test_internal_candidate_prevents_external_request_and_stays_quarantined():
    from app.features.plan_generation.application.registry_assets import AssetRequest
    from app.features.plan_generation.infrastructure.asset_discovery import lookup_assets_with_internal_first
    request = AssetRequest('video', 'EX1', 'Known registry exercise')
    async def internal(requests):
        return {request.request_id: ({'state': 'QUARANTINED', 'clinical_review_state': 'UNREVIEWED'},)}
    class External:
        async def lookup_assets(self, requests):
            assert requests == []
            return []
    result = await lookup_assets_with_internal_first([request], internal_read=internal, external=External())
    assert result[0].external_state == 'NOT_SEARCHED'
    assert result[0].assets[0]['state'] == 'QUARANTINED'


async def test_missing_catalog_is_not_misreported_as_empty_search():
    from app.features.plan_generation.application.registry_assets import AssetRequest
    from app.features.plan_generation.infrastructure.asset_discovery import ConfiguredAssetDiscovery
    def forbidden(*a): raise AssertionError('Unconfigured source must never be dispatched')
    result = await ConfiguredAssetDiscovery(endpoint='', allowed_hosts=[], transport=forbidden).lookup_assets(
        [AssetRequest('instruction', 'EX1', 'Known registry exercise', 'en')])
    assert result[0].state == 'NOT_CONFIGURED'


async def test_instruction_discovery_records_content_but_never_trusts_review_claim():
    from app.features.plan_generation.application.registry_assets import AssetRequest
    from app.features.plan_generation.infrastructure.asset_discovery import ConfiguredAssetDiscovery
    request = AssetRequest('instruction', 'EX1', 'Known registry exercise', 'en')
    def transport(endpoint, requests):
        assert requests[0].public_query().keys() == {'request_id', 'asset_type', 'registry_id', 'query', 'language'}
        return {'results': [{'request_id': request.request_id, 'assets': [{
            'asset_type': 'instruction', 'registry_id': 'EX1', 'language': 'en',
            'source_url': 'https://catalog.example/instruction/1', 'text': 'Source instruction text.',
            'source_version': 'v1', 'license': 'claimed permitted', 'clinical_review_state': 'APPROVED'}]}]}
    result = await ConfiguredAssetDiscovery(endpoint='https://catalog.example/search',
        allowed_hosts=['catalog.example'], transport=transport).lookup_assets([request])
    asset = result[0].assets[0]
    assert result[0].state == 'DISCOVERED_UNREVIEWED'
    assert len(asset['content_sha256']) == 64
    assert asset['clinical_review_state'] == 'UNREVIEWED'
    assert asset['license_state'] == 'UNVERIFIED'


async def test_missing_or_mismatched_receipt_cannot_fill_an_asset():
    from app.features.plan_generation.application.registry_assets import AssetRequest
    from app.features.plan_generation.infrastructure.asset_discovery import ConfiguredAssetDiscovery
    request = AssetRequest('video', 'EX1', 'Known registry exercise')
    def transport(*args):
        return {'results': [{'request_id': request.request_id, 'assets': [{
            'asset_type': 'instruction', 'registry_id': 'OTHER', 'source_url': 'https://catalog.example/x'}]}]}
    result = await ConfiguredAssetDiscovery(endpoint='https://catalog.example/search',
        allowed_hosts=['catalog.example'], transport=transport).lookup_assets([request])
    assert result[0].state == 'INVALID_RESPONSE'
    assert result[0].assets == ()


def test_the_legacy_exercise_videos_table_never_supplies_a_shared_video():
    """REWRITTEN for V4 (staging: exercise_videos holds 0 rows; shared videos were exact-name
    matches with a raw address). An exactly equal name in the legacy table is not an
    association, so it offers nothing; shared videos come only from reviewed associations."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from app.models.exercise_video import ExerciseVideo
    from app.models.exercise_library import ExerciseLibrary
    from app.models.media_asset import ExerciseMediaAssociation, MediaAsset
    from app.features.plan_generation.application.registry_assets import AssetRequest
    from app.features.plan_generation.infrastructure.asset_discovery import shared_video_candidates
    engine = create_engine('sqlite://')
    from sqlalchemy import MetaData, ARRAY, JSON
    metadata = MetaData()
    for model in (ExerciseLibrary, ExerciseVideo, MediaAsset, ExerciseMediaAssociation):
        copy_tables(metadata, model)
    for column in metadata.tables["exercise_library"].columns:
        if isinstance(column.type, ARRAY):
            column.type = JSON()
    metadata.create_all(engine)
    with Session(engine) as db:
        db.add(ExerciseVideo(video_code='shared1', exercise_name='Known registry exercise',
            video_url='https://catalog.example/demo.mp4', is_active=True))
        db.commit()
        request = AssetRequest('video', 'EX1', 'Known registry exercise')
        assert shared_video_candidates(db, [request]) == {}
    engine.dispose()


async def test_discovery_keeps_exercise_and_authored_fallback_unchanged():
    import copy
    from app.features.plan_generation.application.registry_assets import discover_missing_assets
    row = replace(ROW, instructions={}, video_status='not_required')
    plan = _plan({'exercise_id': row.exercise_id, 'name': 'Existing exercise', 'instructions': 'Existing fallback'})
    before = copy.deepcopy(plan)
    receipts = await discover_missing_assets(object(), plan, {row.exercise_id: row}, languages=('en',))
    assert plan == before
    assert receipts[0]['state'] == 'NOT_CONFIGURED'


async def test_verification_time_is_not_spent_on_optional_discovery(monkeypatch):
    from app.features.plan_generation.application import dispatch_budget
    from app.features.plan_generation.application.registry_assets import discover_missing_assets
    monkeypatch.setattr(dispatch_budget, 'monotonic', lambda: 200.0)
    row = replace(ROW, instructions={}, video_status='not_required')
    class Repo:
        async def lookup_assets(self, *a): raise AssertionError('Mandatory verifier budget must be preserved')
    receipts = await discover_missing_assets(Repo(), _plan({'exercise_id': row.exercise_id}),
        {row.exercise_id: row}, languages=('en',), deadline=240.0)
    assert receipts[0]['state'] == 'NOT_SEARCHED_DEADLINE'
