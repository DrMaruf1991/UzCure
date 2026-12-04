"""Verified translations preserve media; arbitrary edits never acquire authority."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.plan_presentations import make_master, derive_presentations
from app.features.plan_generation.application.presentation_authority import project_presentation
from app.features.plan_generation.application.media_binding import confirmed_media, exercise_fingerprint, project_media_authority
from app.features.plan_generation.application.pipeline.registry_binding import RELEASED_BY_PLAN_APPROVAL, LIBRARY_VIDEO_BOUND, registry_review_digest
from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter

PATH = 'phases.0.exercises.0'
URL = '/api/plans/jobs/synthetic-job/media/synthetic-asset/content'
LANGUAGES = ('en','ru','uz','uz-cyrl')

def example(*, doctor_added=False):
    names=dict(zip(LANGUAGES,('Synthetic movement','Синтетическое движение','Sunʼiy harakat','Сунъий ҳаракат')))
    instructions=dict(zip(LANGUAGES,('Synthetic instruction.','Синтетическая инструкция.','Sunʼiy koʻrsatma.','Сунъий кўрсатма.')))
    registry=SimpleNamespace(exercise_id='synthetic-one',registry_content_sha256='a'*64,
        canonical_name=names['en'],display_name_en=names['en'],display_name_ru=names['ru'],
        display_name_uz_latn=names['uz'],display_name_uz_cyrl=names['uz-cyrl'],
        instructions={key:instructions[lang] for key,lang in [('en','en'),('ru','ru'),('uz-Latn','uz'),('uz-Cyrl','uz-cyrl')]})
    exercise=dict(exercise_id=registry.exercise_id,name=names['en'],instructions=instructions['en'],
                  video_url=URL,has_video=True,media_state='available')
    plan={'phases':[{'exercises':[exercise]}]}
    master=make_master(plan,[registry])
    pairs={source:{lang:texts[lang] for lang in LANGUAGES[1:]}
           for source,texts in [(names['en'],names),(instructions['en'],instructions)]}
    fidelity={source:{lang:True for lang in LANGUAGES[1:]} for source in pairs}
    views=derive_presentations(master=master,requested='en',pairs=pairs,fidelity=fidelity)
    review=dict(status='approved',reviewed_by='synthetic-reviewer',content_sha256='a'*64)
    binding=dict(claim_path=PATH,registry_id=registry.exercise_id,media_state='BOUND',release=RELEASED_BY_PLAN_APPROVAL,
        reason_code=LIBRARY_VIDEO_BOUND,media_asset_id='synthetic-asset',preview_candidate_url=URL,
        bound_exercise_fingerprint=exercise_fingerprint(exercise),registry_review_digest=registry_review_digest(review))
    meta={'artifact':{'clinical_master':master,'plan_presentations':views},'safety':{'media_bindings':[binding]}}
    if doctor_added:
        meta['safety']['media_bindings']=[]
        meta['confirmed_media']={PATH:dict(asset_id='synthetic-asset',url=URL,exercise_fingerprint=exercise_fingerprint(exercise))}
    return {**deepcopy(plan),'__meta':meta}, {'synthetic-one':review}

@pytest.mark.parametrize('language',LANGUAGES)
@pytest.mark.parametrize('doctor_added',[False,True])
def test_current_verified_presentation_keeps_exact_media_in_read_and_delivery(language,doctor_added):
    result,reviews=example(doctor_added=doctor_added)
    displayed,info=project_presentation(result,language)
    assert info['displayed_language']==language and info['view_state']=='READY'
    exercise=displayed['phases'][0]['exercises'][0]
    assert confirmed_media(displayed,PATH,exercise)
    assert project_media_authority(displayed,reviews)['phases'][0]['exercises'][0]['video_url']==URL
    writer=SqlPlanWriter(None)
    assert writer._media_for_exercise(displayed,PATH,'synthetic-one',exercise)==(URL,None,'doctor_added' if doctor_added else 'registry')

@pytest.mark.parametrize('field,value',[('name','Arbitrary new name'),('instructions','Arbitrary new instruction.'),('sets',9),('video_url',URL.replace('synthetic-asset','other-asset'))])
def test_an_edit_to_the_translated_exercise_is_not_its_verified_presentation(field,value):
    result,_=example()
    displayed,_=project_presentation(result,'ru')
    exercise=displayed['phases'][0]['exercises'][0]
    exercise[field]=value
    assert not confirmed_media(displayed,PATH,exercise)

@pytest.mark.parametrize('fault',['set_revision','row_revision','unverified','master_mutation','missing_contract'])
def test_stale_or_unverified_translation_cannot_authorize_media(fault):
    result,_=example()
    displayed,_=project_presentation(result,'ru')
    artifact=displayed['__meta']['artifact']; views=artifact['plan_presentations']
    if fault=='set_revision': views['master_revision']='old'
    elif fault=='row_revision': views['presentations']['ru']['revision']='old'
    elif fault=='unverified': views['presentations']['ru']['state']='UNVERIFIED'
    elif fault=='master_mutation': artifact['clinical_master']['plan']['phases'][0]['exercises'][0]['sets']=9
    else: displayed['__meta'].pop('artifact')
    assert not confirmed_media(displayed,PATH,displayed['phases'][0]['exercises'][0])

def test_withdrawn_current_review_still_removes_a_translated_library_video():
    result,_=example()
    displayed,_=project_presentation(result,'ru')
    assert not project_media_authority(displayed,{})['phases'][0]['exercises'][0]['video_url']


@pytest.mark.parametrize('malformation', ['missing_name', 'null_name', 'list_name', 'invalid_sets'])
@pytest.mark.parametrize('authority', ['absent', 'doctor', 'library'])
def test_invalid_exercise_media_is_refused_without_a_validation_exception(malformation, authority):
    result, _ = example(doctor_added=authority == 'doctor')
    if authority == 'absent':
        result = {}
    exercise = dict(name='Synthetic movement', instructions='Synthetic instruction.',
                    video_url=URL, has_video=True, media_state='available')
    if malformation == 'missing_name':
        exercise.pop('name')
    elif malformation == 'null_name':
        exercise['name'] = None
    elif malformation == 'list_name':
        exercise['name'] = []
    else:
        exercise['sets'] = 'not-an-integer'
    assert confirmed_media(result, PATH, exercise) is False
    assert SqlPlanWriter(None)._media_for_exercise(result, PATH, 'synthetic-one', exercise) == (None, None, None)

def test_no_authority_does_not_validate_an_untrusted_exercise(monkeypatch):
    from app.features.plan_generation.application import media_binding

    def forbidden(*args):
        raise AssertionError('no authority must short-circuit before fingerprint validation')

    monkeypatch.setattr(media_binding, '_media_exercise_fingerprint', forbidden)
    assert confirmed_media({}, PATH, {'name': 'Synthetic movement', 'video_url': URL}) is False


@pytest.mark.parametrize('doctor_added', [False, True])
@pytest.mark.parametrize('malformation', ['missing_name', 'null_name', 'list_name', 'invalid_sets'])
def test_invalid_localized_canonical_exercise_never_authorizes_media(doctor_added, malformation):
    from app.features.plan_generation.application.plan_presentations import master_revision_of, content_revision

    result, _ = example(doctor_added=doctor_added)
    artifact = result['__meta']['artifact']
    master, views = artifact['clinical_master'], artifact['plan_presentations']
    canonical = master['plan']['phases'][0]['exercises'][0]
    if malformation == 'missing_name':
        canonical.pop('name')
    elif malformation == 'null_name':
        canonical['name'] = None
    elif malformation == 'list_name':
        canonical['name'] = []
    else:
        canonical['sets'] = 'not-an-integer'
    master['revision'] = master_revision_of(master)
    views['master_revision'] = master['revision']
    for language, row in views['presentations'].items():
        row['master_revision'] = master['revision']
        row['revision'] = content_revision([master['revision'], language, row['text_by_path']])
    displayed, _ = project_presentation(result, 'ru')
    exercise = displayed['phases'][0]['exercises'][0]
    assert confirmed_media(displayed, PATH, exercise) is False
    assert SqlPlanWriter(None)._media_for_exercise(displayed, PATH, 'synthetic-one', exercise) == (None, None, None)


def test_active_master_override_does_not_use_the_old_signed_artifact():
    result,_=example()
    displayed,_=project_presentation(result,'ru')
    displayed['__meta'].update(deepcopy(displayed['__meta']['artifact']))
    displayed['__meta']['plan_presentations']['presentations']['ru']['state']='UNVERIFIED'
    assert not confirmed_media(displayed,PATH,displayed['phases'][0]['exercises'][0])


def test_pending_localized_edit_is_refused_even_with_coherent_revisions():
    from app.features.plan_generation.application.plan_presentations import master_revision_of, content_revision

    result,_=example()
    displayed,_=project_presentation(result,'ru')
    artifact=displayed['__meta']['artifact']
    master,views=artifact['clinical_master'],artifact['plan_presentations']
    master['localized_edit']={'language':'ru','text_by_path':{PATH+'.instructions':'Pending synthetic instruction.'}}
    master['revision']=master_revision_of(master)
    views['master_revision']=master['revision']
    for language,row in views['presentations'].items():
        row['master_revision']=master['revision']
        row['revision']=content_revision([master['revision'],language,row['text_by_path']])
    assert not confirmed_media(displayed,PATH,displayed['phases'][0]['exercises'][0])


def test_identical_declared_text_still_requires_a_current_verified_presentation():
    exercise=dict(name='ROM',instructions='ROM',video_url=URL,has_video=True,media_state='available')
    plan={'untranslated_terms':['ROM'],'phases':[{'exercises':[exercise]}]}
    master=make_master(plan)
    views=derive_presentations(master=master,requested='en',pairs={},fidelity={})
    result={**deepcopy(plan),'__meta':{'artifact':{'clinical_master':master,'plan_presentations':views},
        'confirmed_media':{PATH:dict(asset_id='synthetic-asset',url=URL,exercise_fingerprint=exercise_fingerprint(exercise))}}}
    displayed,info=project_presentation(result,'ru')
    unchanged=displayed['phases'][0]['exercises'][0]
    assert info['view_state']=='READY' and unchanged==exercise
    assert confirmed_media(displayed,PATH,unchanged)
    displayed['__meta']['artifact']['plan_presentations']['presentations']['ru']['state']='UNVERIFIED'
    assert not confirmed_media(displayed,PATH,unchanged)


@pytest.mark.parametrize('language', LANGUAGES)
@pytest.mark.parametrize('doctor_added', [False, True])
def test_exact_typed_public_occurrence_keeps_media_authority(language, doctor_added):
    from app.features.plan_generation.domain import Exercise
    from app.features.plan_generation.domain.entities import API_WITHHELD_EXERCISE_FIELDS

    result, _ = example(doctor_added=doctor_added)
    displayed, _ = project_presentation(result, language)
    exercise = Exercise.model_validate(displayed['phases'][0]['exercises'][0]).model_dump(mode='json')
    for field in API_WITHHELD_EXERCISE_FIELDS:
        exercise.pop(field, None)
    displayed['phases'][0]['exercises'][0] = exercise
    assert confirmed_media(displayed, PATH, exercise)


@pytest.mark.parametrize('language', LANGUAGES[1:])
def test_signed_original_identity_survives_exact_localized_public_serialization(language):
    from app.features.plan_generation.domain import Exercise
    from app.features.plan_generation.domain.entities import API_WITHHELD_EXERCISE_FIELDS
    from app.features.plan_generation.application.pipeline.plan_body import artifact_signature
    from app.features.plan_generation.infrastructure.media_service import _original_exercise

    result, _ = example()
    artifact = result['__meta']['artifact']
    artifact['plan'] = deepcopy(artifact['clinical_master']['plan'])
    artifact['artifact_signature'] = artifact_signature(artifact)
    displayed, _ = project_presentation(result, language)
    exercise = Exercise.model_validate(displayed['phases'][0]['exercises'][0]).model_dump(mode='json')
    for field in API_WITHHELD_EXERCISE_FIELDS:
        exercise.pop(field, None)
    displayed['phases'][0]['exercises'][0] = exercise
    recovered = _original_exercise(displayed, PATH, exercise)
    assert recovered is not None
    assert recovered[0]['exercise_id'] == 'synthetic-one'
    for field, value in [('name', 'Changed name'), ('sets', 9), ('video_url', 'https://other.invalid/video.mp4'), ('unknown', 'not in the exact projection')]:
        changed = {**exercise, field: value}
        assert _original_exercise(displayed, PATH, changed) is None


def test_historical_nonenglish_exact_authority_remains_readable_without_canonical_bridging():
    from app.features.plan_generation.application.pipeline.plan_body import artifact_signature
    from app.features.plan_generation.infrastructure.media_service import _original_exercise

    exercise = dict(name='Синтетическое движение', instructions='Синтетическая инструкция.',
                    exercise_id='historical-synthetic', video_url=URL, has_video=True, media_state='available')
    plan = {'output_language': 'ru', 'phases': [{'exercises': [exercise]}]}
    artifact = {'plan': deepcopy(plan)}
    artifact['artifact_signature'] = artifact_signature(artifact)
    result = {**deepcopy(plan), '__meta': {'artifact': artifact, 'confirmed_media': {PATH: dict(
        asset_id='synthetic-asset', url=URL, exercise_fingerprint=exercise_fingerprint(exercise))}}}
    assert confirmed_media(result, PATH, exercise)
    assert _original_exercise(result, PATH, exercise) is not None
    assert _original_exercise(result, PATH, {**exercise, 'name': 'Changed'}) is None
    result['__meta']['clinical_master'] = None
    assert not confirmed_media(result, PATH, exercise)
    assert _original_exercise(result, PATH, exercise) is None
