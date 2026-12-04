"""Real ORM Doctor admission; synthetic rights/review/bytes, never clinical proof."""
from copy import deepcopy
from decimal import Decimal
import asyncio
from types import SimpleNamespace

import pytest

from app.features.plan_generation.api import media_routes as routes
from app.features.plan_generation.infrastructure import media_service as service
from app.models.media_asset import MediaAsset, ExerciseMediaAssociation, asset_id_for
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_media import PlanGenerationMedia
from tests.unit.test_confirmed_plan_media import db as db_fixture, SCOPE, PATH
from tests.unit.test_native_media_content_route import native as native_fixture

db = db_fixture
native = native_fixture


def test_candidate_admission_is_explicit_and_cannot_take_a_raw_url():
    request = getattr(routes, 'CandidatePreviewRequest', None)
    assert request is not None, 'managed discovery has no explicit plan-preview admission contract'
    body = dict(exercise_path=PATH, expected_patient_id=1, expected_edit_count=0,
                expected_master_revision=None)
    assert request.model_validate(body).expected_master_revision is None
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        request.model_validate({**body, 'source_url': 'https://example.invalid/movie.mp4'})
    # The existing URL request still requires its explicit source address.
    assert routes.PreviewRequest.model_validate({k: v for k, v in body.items()
        if k != 'expected_master_revision'} | {'source_url': 'https://example.invalid/movie.mp4'})


@pytest.fixture
def catalogue(native):
    db, old_id, descriptor, store, row = native
    row.video_managed_object_id = descriptor.object_id
    asset = MediaAsset(id=asset_id_for(descriptor.content_sha256), content_sha256=descriptor.content_sha256,
                       content_type=descriptor.content_type, managed_object_id=descriptor.object_id,
                       origin='synthetic_fixture')
    association = ExerciseMediaAssociation(exercise_id=row.exercise_id, exercise_version=row.version or 1,
        asset_id=asset.id, review_state='approved', review=deepcopy(row.video_content_review),
        segment_start_seconds=Decimal('1.25'), segment_end_seconds=Decimal('4.50'))
    db.add_all([asset, association]); db.flush()
    job = db.get(PlanGenerationJob, SCOPE['job_id'])
    plan = deepcopy(job.result_json)
    plan['phases'][0]['exercises'][0]['exercise_id'] = row.exercise_id
    plan['phases'][0]['exercises'][0]['need_id'] = 'synthetic-need'
    from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
    from app.features.plan_generation.application.pipeline.plan_body import artifact_signature
    plan = current_presentations(plan)
    artifact = plan['__meta']['artifact']
    artifact['plan'] = deepcopy(plan['__meta']['clinical_master']['plan'])
    artifact['artifact_signature'] = artifact_signature(artifact)
    plan['phases'][0]['exercises'][0].pop('exercise_id')
    job.result_json = plan
    db.commit()
    return db, row, asset, association, descriptor, store, old_id


def receipt(db):
    return service.shared_video_review_candidates(db, exercise_path=PATH, **SCOPE)


def admit(db, candidate=None, **changes):
    current = receipt(db)
    return service.preview_catalogue_candidate(db, candidate_id=candidate or current['candidates'][0]['candidate_id'],
        exercise_path=PATH, expected_master_revision=current['master_revision'], **{**SCOPE, **changes})


def test_catalogue_association_becomes_an_exact_native_plan_preview_without_copying_bytes(catalogue):
    db, row, source_asset, association, descriptor, store, old_id = catalogue
    offer = receipt(db)
    assert offer['state'] == 'CANDIDATES_AVAILABLE'
    candidate = offer['candidates'][0]
    assert candidate.get('association_id') == association.id, 'candidate identity drops its association'
    assert len(candidate['candidate_id']) == 64
    assert 'preview_path' not in candidate and 'source_url' not in candidate
    value = admit(db)
    assert value['asset_id'] != old_id
    assert value['segment'] == {'start_seconds': 1.25, 'end_seconds': 4.5}
    asset = db.get(PlanGenerationMedia, value['asset_id'])
    assert asset.content_base64 is None and asset.managed_object_id == descriptor.object_id
    assert asset.registry_media_association_id == association.id
    assert asset.registry_media_asset_id == source_asset.id
    assert asset.registry_exercise_version == row.version
    assert asset.previewed_at is None and asset.confirmed_at is None
    assert store.reads == 0
    assert admit(db)['asset_id'] == asset.id, 'same exact candidate admission should be idempotent'


@pytest.mark.parametrize('change', ['version', 'segment', 'review', 'asset_hash', 'pending', 'forged'])
def test_stale_or_forged_candidate_cannot_be_admitted(catalogue, change):
    db, row, asset, association, *_ = catalogue
    candidate = receipt(db)['candidates'][0]['candidate_id']
    if change == 'version': row.version += 1
    elif change == 'segment': association.segment_end_seconds = Decimal('5.00')
    elif change == 'review': association.review = {**association.review, 'reviewed_by': 'replacement'}
    elif change == 'asset_hash': asset.content_sha256 = 'f' * 64
    elif change == 'pending': association.review_state = 'pending'
    else: candidate = '0' * 64
    db.commit()
    with pytest.raises(service.MediaBindingError):
        admit(db, candidate)


@pytest.mark.parametrize('language', ['en', 'ru', 'uz', 'uz-cyrl'])
def test_candidate_inspection_confirmation_and_publication_use_one_canonical_occurrence(catalogue, monkeypatch, language):
    db, row, source_asset, association, descriptor, store, _ = catalogue
    job = db.get(PlanGenerationJob, SCOPE['job_id'])
    from app.features.plan_generation.application.presentation_authority import project_presentation
    from app.features.plan_generation.domain.entities import Exercise, public_exercise_projection
    displayed, state = project_presentation(job.result_json, language)
    assert state['view_state'] == 'READY'
    displayed['phases'][0]['exercises'][0] = public_exercise_projection(
        Exercise.model_validate(displayed['phases'][0]['exercises'][0]).model_dump(mode='json'))
    job.result_json = displayed; db.commit()
    monkeypatch.setattr(service, 'native_object_store', lambda: store)
    value = admit(db)
    with pytest.raises(service.MediaBindingError, match='Open the demonstration preview'):
        asyncio.run(service.confirm_preview(db, asset_id=value['asset_id'], preview_token=value['preview_token'],
                                           exercise_path=PATH, **SCOPE))
    service.record_inspection(db, asset_id=value['asset_id'], preview_token=value['preview_token'],
                              exercise_path=PATH, **SCOPE)
    confirmed = asyncio.run(service.confirm_preview(db, asset_id=value['asset_id'], preview_token=value['preview_token'],
                                                    exercise_path=PATH, **SCOPE))
    assert confirmed['edit_count'] == 1
    db.expire_all(); job = db.get(PlanGenerationJob, SCOPE['job_id'])
    exercise = job.result_json['phases'][0]['exercises'][0]
    from app.features.plan_generation.application.media_binding import confirmed_media
    from app.features.plan_generation.application.presentation_authority import active_contract
    from app.features.plan_generation.application.plan_presentations import materialize_presentation
    master, views = active_contract(job.result_json)
    expected = materialize_presentation(master, views['presentations'][language], expected_language=language)
    expected_exercise = public_exercise_projection(Exercise.model_validate(expected['phases'][0]['exercises'][0]).model_dump(mode='json'))
    changed_fields = sorted(key for key in set(exercise) | set(expected_exercise)
                            if exercise.get(key) != expected_exercise.get(key))
    assert confirmed_media(job.result_json, PATH, exercise), {'changed_fields': changed_fields,
        'states': {key: value['state'] for key, value in views['presentations'].items()},
        'displayed_language': job.result_json.get('output_language')}
    assert job.result_json['__meta']['confirmed_media'][PATH]['segment'] == value['segment']
    from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter
    assert SqlPlanWriter(db)._media_for_exercise(job.result_json, PATH, row.exercise_id, exercise)[0]
    from app.features.plan_generation.application.presentation_authority import presentation_blocker
    assert presentation_blocker(job.result_json) is None, 'media-only confirmation must preserve all verified prose'
    from app.features.plan_generation.application.presentation_authority import _project_view
    for selected in ('en', 'ru', 'uz', 'uz-cyrl'):
        view, info = _project_view(job.result_json, selected)
        assert info['view_state'] == 'READY'
        assert confirmed_media(view, PATH, view['phases'][0]['exercises'][0]), selected


@pytest.mark.parametrize('scope_change', [{'revision': 1}, {'patient_id': 2}, {'clinic_id': 2}, {'doctor_id': 8}])
def test_candidate_admission_does_not_cross_scope_or_revision(catalogue, scope_change):
    db, *_ = catalogue
    offer = receipt(db)
    with pytest.raises(service.MediaBindingError):
        service.preview_catalogue_candidate(db, candidate_id=offer['candidates'][0]['candidate_id'],
            exercise_path=PATH, expected_master_revision=offer['master_revision'], **{**SCOPE, **scope_change})


def test_candidate_master_revision_is_required_even_when_edit_count_did_not_change(catalogue):
    db, *_ = catalogue
    offer = receipt(db)
    with pytest.raises(service.MediaBindingError):
        service.preview_catalogue_candidate(db, candidate_id=offer['candidates'][0]['candidate_id'],
            exercise_path=PATH, expected_master_revision='0' * 64, **SCOPE)


@pytest.mark.parametrize('change', ['pending', 'segment', 'version', 'registration'])
def test_admitted_candidate_rechecks_source_before_inspection_and_playback(catalogue, change):
    db, row, _, association, *_ = catalogue
    value = admit(db)
    if change == 'pending': association.review_state = 'pending'
    elif change == 'segment': association.segment_end_seconds = Decimal('5.00')
    elif change == 'version': row.version += 1
    else: row.video_managed_object_id = None
    db.commit()
    with pytest.raises(service.MediaBindingError):
        service.record_inspection(db, asset_id=value['asset_id'], preview_token=value['preview_token'],
                                  exercise_path=PATH, **SCOPE)
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        routes.read_content(db, job_id=SCOPE['job_id'], asset_id=value['asset_id'],
                            user=SimpleNamespace(id=7, role='doctor'), clinic_id=1, range_header=None)


def test_same_edit_master_change_invalidates_existing_preview(catalogue):
    db, *_ = catalogue
    value = admit(db)
    job = db.get(PlanGenerationJob, SCOPE['job_id'])
    plan = deepcopy(job.result_json)
    plan['__meta']['clinical_master']['revision'] = '0' * 64
    job.result_json = plan; db.commit()
    with pytest.raises(service.MediaBindingError):
        service.record_inspection(db, asset_id=value['asset_id'], preview_token=value['preview_token'],
                                  exercise_path=PATH, **SCOPE)


def test_changed_association_is_rechecked_at_final_plan_publication(catalogue, monkeypatch):
    test_candidate_inspection_confirmation_and_publication_use_one_canonical_occurrence(catalogue, monkeypatch, 'en')
    db, _, _, association, *_ = catalogue
    from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter
    from app.features.plan_generation.domain import JobNotApprovable
    writer = SqlPlanWriter(db)
    scope = dict(job_id=SCOPE['job_id'], doctor_id=SCOPE['doctor_id'], clinic_id=SCOPE['clinic_id'])
    writer._prepare_media_authority(db.get(PlanGenerationJob, SCOPE['job_id']).result_json, **scope)
    association.review_state = 'pending'; db.commit()
    with pytest.raises(JobNotApprovable):
        writer._prepare_media_authority(db.get(PlanGenerationJob, SCOPE['job_id']).result_json, **scope)


def test_current_source_rights_are_required_and_no_usage_is_written_on_refusal(catalogue):
    db, _, _, _, descriptor, *_ = catalogue
    from app.models.source_permission import SourcePermissionUsage, SourcePermissionGrant, SourcePermissionResource
    from app.features.plan_generation.infrastructure.source_permission_repo import SourcePermissionRepository
    from tests.unit.media_permission_fixture import media_actor
    resource = db.query(SourcePermissionResource).filter_by(content_sha256=descriptor.content_sha256).one()
    grant = db.query(SourcePermissionGrant).filter_by(resource_id=resource.id).one()
    with media_actor(900):
        SourcePermissionRepository(db).revoke(grant.id, expected_revision=grant.current_revision,
                                              reason_reference='synthetic withdrawal before candidate admission')
        db.commit()
    before = db.query(SourcePermissionUsage).count()
    with pytest.raises(service.MediaBindingError) as caught:
        admit(db)
    assert caught.value.status == 403
    assert db.query(SourcePermissionUsage).count() == before


def test_capacity_refusal_rolls_back_usage_and_plan_media_together(catalogue, monkeypatch):
    db, *_ = catalogue
    from app.models.source_permission import SourcePermissionUsage
    before = (db.query(SourcePermissionUsage).count(), db.query(PlanGenerationMedia).count())
    monkeypatch.setattr(service, 'MAX_UNCONFIRMED_PREVIEWS', 0)
    with pytest.raises(service.MediaBindingError) as caught:
        admit(db)
    assert caught.value.status == 429
    assert (db.query(SourcePermissionUsage).count(), db.query(PlanGenerationMedia).count()) == before


@pytest.mark.parametrize('start,end', [(None, Decimal('4')), (Decimal('1'), None),
    (Decimal('-1'), Decimal('4')), (Decimal('4'), Decimal('4'))])
def test_invalid_segments_never_create_plan_previews(catalogue, start, end):
    db, _, _, association, *_ = catalogue
    before = receipt(db)['candidates'][0]['candidate_id']
    association.segment_start_seconds, association.segment_end_seconds = start, end
    # Equality is constrained by the source table. All other malformed
    # segments are explicitly refused by the admission owner as well.
    if start == end:
        from sqlalchemy.exc import IntegrityError
        with pytest.raises(IntegrityError): db.commit()
        db.rollback()
        return
    db.commit()
    with pytest.raises(service.MediaBindingError):
        service.preview_catalogue_candidate(db, candidate_id=before, exercise_path=PATH,
            expected_master_revision=receipt(db)['master_revision'], **SCOPE)


def test_namesake_source_identity_never_becomes_the_target_exercise_identity(catalogue):
    db, source, _, association, *_ = catalogue
    from app.models.exercise_library import ExerciseLibrary
    from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
    from app.features.plan_generation.application.pipeline.plan_body import artifact_signature
    target = ExerciseLibrary(exercise_id='route-target-synthetic', canonical_name=source.canonical_name,
        specialty=source.specialty, instructions={'en': 'Synthetic target instruction'}, is_active=True,
        approval_status='approved', version=1)
    db.add(target); db.flush()
    job = db.get(PlanGenerationJob, SCOPE['job_id']); plan = deepcopy(job.result_json)
    plan['phases'][0]['exercises'][0]['exercise_id'] = target.exercise_id
    plan = current_presentations(plan)
    artifact = plan['__meta']['artifact']; artifact['plan'] = deepcopy(plan['__meta']['clinical_master']['plan'])
    artifact['artifact_signature'] = artifact_signature(artifact)
    plan['phases'][0]['exercises'][0].pop('exercise_id'); job.result_json = plan; db.commit()
    found = receipt(db)
    assert found['registry_id'] == target.exercise_id
    assert found['candidates'][0]['association'] == 'reviewed_for_namesake_exercise'
    assert found['candidates'][0]['clinical_review_state'] == 'UNREVIEWED_FOR_THIS_EXERCISE'
    value = admit(db)
    saved = db.get(PlanGenerationMedia, value['asset_id'])
    assert saved.registry_exercise_id == source.exercise_id != target.exercise_id
    assert saved.registry_media_association_id == association.id
    assert value['registry_candidate']['target_match'] == 'doctor_confirmation_required'


def test_partial_saved_candidate_identity_cannot_downgrade_to_legacy_publication(catalogue, monkeypatch):
    test_candidate_inspection_confirmation_and_publication_use_one_canonical_occurrence(catalogue, monkeypatch, 'en')
    db, *_ = catalogue
    job = db.get(PlanGenerationJob, SCOPE['job_id']); result = deepcopy(job.result_json)
    record = result['__meta']['confirmed_media'][PATH]
    asset = db.get(PlanGenerationMedia, record['asset_id'])
    asset.registry_media_association_id = None
    record.pop('registry_candidate'); job.result_json = result; db.commit()
    from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter
    from app.features.plan_generation.domain import JobNotApprovable
    with pytest.raises(JobNotApprovable):
        SqlPlanWriter(db)._prepare_media_authority(result, job_id=SCOPE['job_id'], doctor_id=7, clinic_id=1)


def test_unknown_declared_target_identity_contract_never_uses_legacy_authority():
    from tests.unit.test_localized_media_authority import example
    from app.features.plan_generation.application.media_binding import confirmed_media
    result, _ = example(doctor_added=True)
    result['__meta']['confirmed_media'][PATH]['exercise_identity_contract'] = 'unknown-contract/999'
    assert not confirmed_media(result, PATH, result['phases'][0]['exercises'][0])
