"""Missing exercise discovery and explicit external video review stay connected."""
from copy import deepcopy
import pytest
from tests.unit.test_shared_video_candidates_api import client, db, request, PATH, SCOPE  # noqa: F401
from app.features.plan_generation.application.registry_assets import AssetLookup, discover_missing_assets
from app.models.exercise_library import ExerciseLibrary
from app.models.plan_generation_job import PlanGenerationJob


async def test_no_id_exercise_uses_admitted_gap_query_for_actual_asset_discovery():
    seen = []
    class Repo:
        async def lookup_assets(self, requests):
            seen.extend(requests)
            return [AssetLookup(r.request_id, 'NOT_FOUND', 'public_asset_sources') for r in requests]
    plan = {'phases': [{'exercises': [{'name': 'Authored display name', 'need_id': 'gap-1'}]}]}
    original = deepcopy(plan)
    # REWRITTEN for V2 (staging: 12 of 24 refused reviewed videos reached no gap): a video is missing only when its final binding is not deliverable, so the media stage passes bind_media's ledger.
    ledger = [{'claim_path': 'phases.0.exercises.0', 'registry_id': None, 'media_state': 'DOCTOR_MAY_ADD'}]
    result = await discover_missing_assets(Repo(), plan, {}, gap_queries={'gap-1': 'Wheelchair transfer'},
                                           known_identifiers=(), media_bindings=ledger)
    assert {r.asset_type for r in seen} == {'exercise', 'video'}
    assert all(r.query == 'Wheelchair transfer' and r.registry_id == '' for r in seen)
    assert all('gap-1' not in str(r.public_query()) for r in seen)
    assert result and plan == original


def _external_receipt(db):  # noqa: F811
    job = db.get(PlanGenerationJob, SCOPE['job_id'])
    result = deepcopy(job.result_json)
    original = {k: deepcopy(v) for k, v in result.items() if k != '__meta'}
    result['__meta']['artifact'] = {'plan': original, 'asset_retrieval': [{
        'asset_type': 'video', 'registry_id': 'OCC_WHEELCHAIR_012', 'delivered_paths': [PATH],
        'request_id': 'receipt-1', 'state': 'DISCOVERED_UNREVIEWED', 'source': 'wikimedia_commons',
        'assets': [{'asset_type': 'video', 'registry_id': 'OCC_WHEELCHAIR_012',
            'candidate_role': 'video_search_result', 'state': 'QUARANTINED',
            'clinical_review_state': 'UNREVIEWED', 'license_state': 'UNVERIFIED',
            'source': 'wikimedia_commons', 'source_record_id': '123', 'source_version': '2026-01-01',
            'source_url': 'https://commons.wikimedia.org/wiki/File:Transfer.webm',
            'media_source_url': 'https://upload.wikimedia.org/wikipedia/commons/a/ab/Transfer.webm',
            'mime': 'video/webm', 'source_rights_metadata': {'LicenseShortName': {'value': 'CC BY-SA'}},
            'title': 'Transfer'}]}]}
    from app.features.plan_generation.application.pipeline.plan_body import artifact_signature
    result["__meta"]["artifact"]["artifact_signature"] = artifact_signature(result["__meta"]["artifact"])
    job.result_json = result
    db.query(ExerciseLibrary).filter(ExerciseLibrary.exercise_id == 'NEURO_SCI_UL_WC_PROP_001').one().is_active = False
    db.commit()
    return result


def test_a_stored_external_video_search_result_is_never_offered(client, db):  # noqa: F811
    """REWRITTEN for V4/V3 (owner media rules, 2026-10-11). This pinned the Wikimedia
    Commons video candidates (raw upload.wikimedia.org addresses) reaching the
    doctor's Add Video box. Candidates now come only from reviewed exercise-media
    associations; automated external video search is disabled (staging: 10/10
    receipts BLOCKED_PERMISSION, 0 requests). An artifact recorded before still
    loads, its search result is not offered, and no external address reaches the
    client. The doctor adds a URL."""
    from app.models.media_asset import ExerciseMediaAssociation

    db.query(ExerciseMediaAssociation).delete()
    db.commit()
    before = _external_receipt(db)
    response = request(client)
    assert response.status_code == 200
    result = response.json()
    assert result['candidates'] == [] and result['state'] == 'NOT_FOUND'
    assert 'wikimedia' not in response.text
    assert db.get(PlanGenerationJob, SCOPE['job_id']).result_json == before


def test_real_public_serializer_keeps_shared_candidate_identity_in_original_artifact(client, db):  # noqa: F811
    from app.features.plan_generation.domain.entities import GeneratedPlan
    from app.features.plan_generation.application.pipeline.plan_body import artifact_signature
    job = db.get(PlanGenerationJob, SCOPE['job_id'])
    original = deepcopy(job.result_json)
    body = {k: v for k, v in original.items() if k != '__meta'}
    body['phases'][0]['exercises'][0]['need_id'] = 'source-need'
    body['phases'][0]['exercises'][0]['registry_gap_reason'] = 'source reason'
    public = GeneratedPlan.model_validate(body).to_api_dict()
    assert 'exercise_id' not in public['phases'][0]['exercises'][0]
    artifact = {'plan': body}
    artifact['artifact_signature'] = artifact_signature(artifact)
    public['__meta'] = {**original['__meta'], 'artifact': artifact}
    job.result_json = public
    db.commit()
    result = request(client).json()
    assert result['state'] == 'CANDIDATES_AVAILABLE'
    assert result['registry_id'] == 'OCC_WHEELCHAIR_012'
    assert result['candidates'][0]['source_registry_id'] == 'NEURO_SCI_UL_WC_PROP_001'


@pytest.mark.parametrize('query,identifiers,state', [('', (), 'NOT_SEARCHED_QUERY_UNBOUND'),
    ('Alex Person transfer', ('Alex Person',), 'NOT_SEARCHED_PRIVACY'),
    ('email person@example.com transfer', (), 'NOT_SEARCHED_PRIVACY')])
async def test_no_id_discovery_never_sends_unbound_or_identifying_text(query, identifiers, state):
    class Repo:
        async def lookup_assets(self, requests):
            raise AssertionError('Forbidden source query reached external port')
    receipts = await discover_missing_assets(Repo(), {'phases': [{'exercises': [{'need_id': 'n', 'name': 'PRIVATE narrative'}]}]},
        {}, gap_queries={'n': query}, known_identifiers=identifiers)
    assert {r['state'] for r in receipts} == {state}


@pytest.mark.parametrize('change', ['name', 'dose', 'path', 'registry', 'media_host', 'page_host', 'mime', 'tampered'])
def test_external_receipt_cannot_rebind_changed_exercise_or_unsafe_source(client, db, change):  # noqa: F811
    from app.features.plan_generation.application.pipeline.plan_body import artifact_signature
    result = _external_receipt(db)
    artifact = result['__meta']['artifact']
    receipt = artifact['asset_retrieval'][0]
    asset = receipt['assets'][0]
    if change == 'name':
        result['phases'][0]['exercises'][0]['name'] = 'Changed clinical task'
    elif change == 'dose':
        result['phases'][0]['exercises'][0]['sets'] = 99
    elif change == 'path':
        receipt['delivered_paths'] = ['phases.9.exercises.0']
    elif change == 'registry':
        asset['registry_id'] = 'OTHER'
    elif change == 'media_host':
        asset['media_source_url'] = 'https://127.0.0.1/x.webm'
    elif change == 'page_host':
        asset['source_url'] = 'https://example.com/untrusted'
    elif change == 'mime':
        asset['mime'] = 'text/html'
    elif change == 'tampered':
        asset['title'] = 'Altered without updating artifact hash'
    if change != 'tampered':
        artifact['artifact_signature'] = artifact_signature(artifact)
    db.get(PlanGenerationJob, SCOPE['job_id']).result_json = result
    db.commit()
    response = request(client)
    assert response.status_code == 200
    assert response.json()['candidates'] == []
