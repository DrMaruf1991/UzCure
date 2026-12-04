"""Whole synthetic legacy-browser fixtures through current real PostgreSQL owners.

All source completions are separately declared input data before construction and
signing. Supplied English/Russian pairs are test data, not translation evidence.
"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import uuid

import pytest
from sqlalchemy import text

from tests.features.plan_generation.api import test_approval as approval
from tests.features.plan_generation.api import review_route_harness as harness

BACKEND = 'acf7f21982674812a8dd8a60ccf6678ddb635915'
INPUT = Path('/audit/tests/independence/legacy-owner-inputs.json')
COMPLETIONS = Path('/audit/tests/independence/legacy-owner-completions.json')


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(approval, '_TEST_CLINIC_ID', harness.CLINIC_ID)
    approval._disable_rate_limit.__wrapped__(monkeypatch)
    monkeypatch.setattr(approval, '_TEST_PATIENT_ID', 42)
    seeded = approval._seed_fk_targets.__wrapped__()
    next(seeded)
    seeded.close()
    # A second synthetic patient has a distinct synthetic account: the real
    # schema forbids two patients for one (user_id, clinic_id) pair.
    from app.db.database import SessionLocal
    with SessionLocal() as db:
        db.execute(text("INSERT INTO users (id,phone_verified,role,is_active,created_at,updated_at) "
                        "VALUES (8,true,'patient',true,NOW(),NOW()) ON CONFLICT (id) DO NOTHING"))
        db.execute(text("INSERT INTO patients (id,clinic_id,user_id,enrollment_status) "
                        "VALUES (7,11,8,'active') ON CONFLICT (id) DO NOTHING"))
        db.execute(text("INSERT INTO doctor_patient (clinic_id,patient_id,doctor_id,role,status) "
                        "VALUES (11,7,7,'specialist','active') ON CONFLICT DO NOTHING"))
        db.commit()
    owner = approval.client.__wrapped__(monkeypatch)
    yield next(owner)
    owner.close()


def put(body, path, value):
    keys = path.split('.')
    for key in keys[:-1]:
        body = body[int(key)] if isinstance(body, list) else body.setdefault(key, {})
    if isinstance(body, list):
        body[int(keys[-1])] = deepcopy(value)
    else:
        body[keys[-1]] = deepcopy(value)


def editable_copy(result):
    """Mirror the UI's explicit withoutApplicability request-data projection."""
    body = deepcopy(result)
    for phase in body.get('phases') or []:
        for exercise in phase.get('exercises') or []:
            exercise.pop('dose_applicability', None)
    return body


def current_result(english, requested='en', native=None):
    from app.features.plan_generation.application.plan_presentations import (
        LANGUAGES, _authored_texts, content_revision, empty_presentations,
        make_master, presentation_texts, materialize_presentation,
    )
    from app.features.plan_generation.infrastructure.fixture_provider import fixture_translation
    from app.features.plan_generation.application.pipeline.plan_body import artifact_signature

    result = deepcopy(english)
    meta = result.setdefault('__meta', {})
    assert not any(key in meta for key in ('clinical_master', 'plan_presentations', 'artifact'))
    body = {key: deepcopy(value) for key, value in result.items() if key != '__meta'}
    body['output_language'] = 'en'
    master = make_master(body)
    views = empty_presentations(master, requested)
    supplied = presentation_texts(native) if native is not None else None
    for language in LANGUAGES[1:]:
        source = _authored_texts(master)
        if language == requested and supplied is not None:
            assert source.keys() <= supplied.keys(), sorted(source.keys() - supplied.keys())
            texts = {path: supplied[path] for path in source}
            reason = 'synthetic_supplied_frontend_fixture_pairs'
        else:
            texts = {path: fixture_translation(value, language) for path, value in source.items()}
            reason = 'synthetic_contract_fixture'
        views['presentations'][language].update(state='READY', text_by_path=texts,
            reason=reason, revision=content_revision([master['revision'], language, texts]))
        if supplied is not None and language == requested:
            from app.features.plan_generation.application.plan_presentations import _validate_text_map
            failures = []
            for path, value in source.items():
                try:
                    _validate_text_map({path: value}, {path: texts[path]}, language=language)
                except ValueError as error:
                    failures.append({'path': path, 'reason': str(error),
                                     'supplied_english': value, 'supplied_native': texts[path]})
            if failures:
                Path('/proof-logs/synthetic-native-pair-refusals.json').write_text(
                    json.dumps(failures, ensure_ascii=False, indent=2) + '\n')
        materialize_presentation(master, views['presentations'][language], expected_language=language)
    views['displayed_language'] = requested
    views['review'] = {'scope': 'doctor_review', 'languages': {
        language: {'state': 'READY', 'unverified_detail': [], 'text_by_requirement': {},
                   'text_by_disclosure': {}}
        for language in LANGUAGES[1:]}}
    artifact = {'clinical_master': master, 'plan_presentations': views}
    artifact['artifact_signature'] = artifact_signature(artifact)
    meta['artifact'] = artifact
    return result


def capture_get(client, result, job, *, suffix, edit_count=None):
    from app.db.database import SessionLocal
    job_id = job['job_id'] if suffix == 'current' else uuid.uuid4().hex
    if suffix == 'current':
        # Independent synthetic locale scenarios reuse the frontend fixture's
        # declared job ID, after removing only this disposable prior scenario.
        with SessionLocal() as db:
            db.execute(text('DELETE FROM plan_generation_jobs WHERE id=:job'), {'job': job_id})
            db.commit()
    harness.add_job(SessionLocal, job_id=job_id, result=result, patient_id=job['patient_id'],
        edit_count=job['edit_count'] if edit_count is None else edit_count,
        request_payload={'output_language': job.get('output_language') or 'en'})
    response = client.get('/api/plans/jobs/' + job_id)
    assert response.status_code == 200, response.text
    read = response.json()
    assert read['patient_id'] == job['patient_id']
    assert read['review']['revision'] == read['review']['readiness']['revision'] == read['edit_count']
    return read


def test_export_current_whole_browser_variants(client):
    from app.db.database import SessionLocal
    from app.features.plan_generation.api import routes
    from app.features.plan_generation.domain.entities import GeneratedPlan
    from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter
    from app.features.plan_generation.infrastructure.activation_transaction import SqlActivationTransaction

    assert routes.SqlPlanWriter is SqlPlanWriter and routes.SqlActivationTransaction is SqlActivationTransaction
    inputs = json.loads(INPUT.read_text())
    completion = json.loads(COMPLETIONS.read_text())
    assert inputs['synthetic'] is True and completion['synthetic'] is True
    results = {}
    negatives = {}
    variant_errors = []
    for key in ('default_job', 'russian_job', 'media_job'):
        try:
            job = inputs[key]
            language = job.get('output_language') or 'en'
            # The negative is the exact old stored payload, with no invented
            # presentation/review/signature evidence added by this producer.
            original = deepcopy(job['result'])
            before = capture_get(client, original, job, suffix='original')
            errors = []
            try:
                GeneratedPlan.model_validate(job['result'])
            except Exception as error:
                errors = [{'path': '.'.join(map(str, item['loc'])), 'type': item['type']}
                          for item in error.errors()]
            assert errors, 'The untouched legacy source must demonstrate its incomplete structural input'
            negatives[key] = {'original_job': before, 'original_schema_errors': errors}
            Path('/proof-logs/original-variant-negatives.json').write_text(
                json.dumps(negatives, ensure_ascii=False, indent=2) + '\n')
            english = deepcopy(inputs['default_job']['result'] if language == 'ru' else job['result'])
            native = deepcopy(job['result']) if language == 'ru' else None
            changes = completion['variants'][key]
            for path, value in changes.items():
                put(english, path, value)
                if native is not None:
                    put(native, path, value)
            GeneratedPlan.model_validate(english)
            native_format_negative = None
            if native is not None:
                try:
                    current_result(english, language, native)
                except ValueError as error:
                    native_format_negative = {'exception_class': type(error).__name__, 'reason': str(error),
                        'interpretation': 'Clinically equivalent natural Russian is conservatively refused by the strict numeric-format contract; not evidence of wrong clinical translation.',
                        'pairs': json.loads(Path('/proof-logs/synthetic-native-pair-refusals.json').read_text())}
                assert native_format_negative is not None
                for path, value in completion.get('native_text_completions', {}).get(key, {}).items():
                    put(native, path, value)
            empty_safety_negative = None
            if key == 'media_job':
                empty = deepcopy(english)
                empty['safety_alerts'] = []
                empty_result = current_result(empty)
                empty_read = capture_get(client, empty_result, job, suffix='empty-safety')
                empty_request = {'expected_patient_id': job['patient_id'],
                    'expected_edit_count': empty_read['edit_count'],
                    'expected_master_revision': empty_read['result']['__meta']['presentation']['master_revision'],
                    'media_accepted_without_video': ['phases.0.exercises.1']}
                empty_answer = client.post('/api/plans/jobs/' + empty_read['job_id'] + '/approve-activate', json=empty_request)
                assert empty_answer.status_code == 409
                assert empty_answer.json()['reason'] == 'REQUIRED_SECTION_BLANK'
                assert 'safety_alerts' in empty_answer.json()['details']['paths']
                empty_safety_negative = {'succeeded_job': empty_read, 'approve_request': empty_request,
                    'approve_response': {'status': 409, 'body': empty_answer.json()},
                    'interpretation': 'Missing required clinical safety section; media was explicitly answered and is not the refusal owner.'}
            current = current_result(english, language, native)
            read = capture_get(client, current, job, suffix='current')
            expected = native if native is not None else english
            for pi, phase in enumerate(expected['phases']):
                for ei, exercise in enumerate(phase['exercises']):
                    actual = read['result']['phases'][pi]['exercises'][ei]
                    assert actual['name'] == exercise['name']
                    for field in ('sets', 'reps', 'days_per_week', 'stop_if_pain_exceeds', 'duration_minutes', 'hold_seconds'):
                        if field in exercise:
                            assert actual.get(field) == exercise[field], (key, pi, ei, field)
            item = {'original_job': before, 'original_schema_errors': errors,
                    'declared_input_completions': changes, 'succeeded_job': read,
                    'supplied_names_and_structured_dose_fidelity': True}
            if native_format_negative is not None:
                item['native_format_negative'] = native_format_negative
                item['declared_native_text_completions'] = completion['native_text_completions'][key]
            if empty_safety_negative is not None:
                item['empty_safety_negative'] = empty_safety_negative
            results[key] = item
            Path('/proof-logs/browser-variant-partial.json').write_text(json.dumps(
                {'variants': results, 'errors': variant_errors}, ensure_ascii=False, indent=2) + '\n')
            if key == 'default_job':
                edited = editable_copy(read['result'])
                edited['phases'][0]['exercises'][0].update(sets=4, reps=10, days_per_week=5, stop_if_pain_exceeds=3)
                request = {'edited_result': edited, 'edited_language': 'en',
                           'expected_edit_count': read['edit_count'],
                           'expected_master_revision': read['result']['__meta']['presentation']['master_revision']}
                answer = client.post('/api/plans/jobs/' + read['job_id'] + '/edit', json=request)
                item.update(edit_request=request, edit_response={'status': answer.status_code, 'body': answer.json()})
                assert answer.status_code == 200, answer.text
                after = client.get('/api/plans/jobs/' + read['job_id']).json()
                assert answer.json()['edit_count'] == after['edit_count'] == read['edit_count'] + 1
                assert after['review']['revision'] == after['review']['readiness']['revision'] == after['edit_count']
                assert after['result']['phases'][0]['exercises'][0]['sets'] == 4
                item.update(edit_request=request, edit_response={'status': 200, 'body': answer.json()}, edited_job=after)
            if key == 'media_job':
                assert len(read['review']['exercises']) == 2
                request = {'expected_patient_id': job['patient_id'], 'expected_edit_count': read['edit_count'],
                           'expected_master_revision': read['result']['__meta']['presentation']['master_revision'],
                           'note': 'Synthetic media fixture: the movement is familiar to this patient.',
                           'critical_safety_acknowledged': False, 'finding_dispositions': []}
                answer = client.post('/api/plans/jobs/' + read['job_id'] + '/approve-activate', json=request)
                item.update(approve_request=request, approve_response={'status': answer.status_code, 'body': answer.json()})
                assert answer.status_code == 201, answer.text
                after = client.get('/api/plans/jobs/' + read['job_id']).json()
                replay = client.get('/api/plans/jobs/' + read['job_id'] + '/activation')
                assert replay.status_code == 200 and replay.json()['replayed'] is True
                from app.models.plan_generation_job import PlanGenerationJob
                from app.features.plan_generation.application.approval_use_case import MEDIA_CLOSED_FLAG
                with SessionLocal() as db:
                    saved = db.get(PlanGenerationJob, read['job_id']).result_json
                    bound = next(row for row in saved['__meta']['safety']['media_bindings']
                                 if row['claim_path'] == 'phases.0.exercises.1')
                    assert bound.get(MEDIA_CLOSED_FLAG) is True and bound.get('accepted_without_video') is not True
                item.update(approve_request=request, approve_response={'status': 201, 'body': answer.json()},
                            approved_job=after, activation_response={'status': 200, 'body': replay.json()},
                            unanswered_media_closed_without_fabricated_acceptance=True)
            results[key] = item
        except Exception as error:
            variant_errors.append({'variant': key, 'exception_class': type(error).__name__, 'message': str(error)[:1200]})
        Path('/proof-logs/browser-variant-partial.json').write_text(json.dumps({'variants': results, 'errors': variant_errors}, ensure_ascii=False, indent=2) + '\n')
    with SessionLocal() as db:
        assert db.execute(text('SELECT count(*) FROM plan_generation_calls')).scalar_one() == 0
    sources = ['tests/independence/test_export_legacy_owner_variants.py',
               'app/features/plan_generation/application/approval_use_case.py',
               'app/features/plan_generation/application/approval_readiness.py',
               'app/features/plan_generation/application/plan_presentations.py',
               'app/features/plan_generation/api/routes.py']
    exchange = {'schema': 'uzcure-browser-variant-exchanges/1', 'synthetic': True, 'variants': results,
        'provenance': {'backend_commit': BACKEND, 'provider_calls': 0,
            'input_sha256': hashlib.sha256(INPUT.read_bytes()).hexdigest(),
            'completion_sha256': hashlib.sha256(COMPLETIONS.read_bytes()).hexdigest(),
            'source_sha256': {name: hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in sources},
            'captured_at': datetime.now(timezone.utc).isoformat(),
            'locale_pair_evidence': 'Explicit synthetic frontend EN/RU pair data; other locales are canonical structural test markers, not clinical localization acceptance.'}}
    exchange['variant_errors'] = variant_errors
    Path('/proof-logs/browser-variant-exchanges.json').write_text(json.dumps(exchange, ensure_ascii=False, indent=2) + '\n')
    assert not variant_errors, variant_errors


def test_export_additional_current_interaction_variants(client):
    from app.db.database import SessionLocal
    from tests.features.plan_generation.contract.scenarios import SCENARIOS

    inputs = json.loads(INPUT.read_text())
    completions = json.loads(COMPLETIONS.read_text())
    base = deepcopy(inputs['default_job']['result'])
    for path, value in completions['variants']['default_job'].items():
        put(base, path, value)
    results = {}
    errors = []

    def seed(result):
        job = {'job_id': uuid.uuid4().hex, 'patient_id': 42, 'edit_count': 0, 'output_language': 'en'}
        return capture_get(client, current_result(result), job, suffix='current')

    def edit(read, body):
        request = {'edited_result': body, 'edited_language': 'en', 'expected_edit_count': read['edit_count'],
                   'expected_master_revision': read['result']['__meta']['presentation']['master_revision']}
        response = client.post('/api/plans/jobs/' + read['job_id'] + '/edit', json=request)
        record = {'edit_request': request, 'edit_response': {'status': response.status_code, 'body': response.json()}}
        assert response.status_code == 200, response.text
        reopened = client.get('/api/plans/jobs/' + read['job_id'])
        assert reopened.status_code == 200
        after = reopened.json()
        assert after['edit_count'] == response.json()['edit_count'] == read['edit_count'] + 1
        assert after['review']['revision'] == after['review']['readiness']['revision'] == after['edit_count']
        record['edited_job'] = after
        return record

    for name in ('decisions_only', 'required_days_gap', 'move_first_exercise', 'whole_prescription'):
        try:
            body = deepcopy(next(s.result for s in SCENARIOS if s.name == 'decisions_only')) \
                if name == 'decisions_only' else deepcopy(base)
            body['plan_metadata']['patient_id'] = '42'
            if name == 'required_days_gap':
                body['phases'][0]['exercises'][2]['days_per_week'] = None
            read = seed(body)
            item = {'succeeded_job': read, 'source': 'canonical decisions_only' if name == 'decisions_only'
                    else 'exact supplied English source plus declared completions',
                    'source_changes_before_signing': {'plan_metadata.patient_id': '42',
                        **({'phases.0.exercises.2.days_per_week': None} if name == 'required_days_gap' else {})}}
            results[name] = item
            if name == 'decisions_only':
                assert any(row['kind'] == 'finding_group' and 'f-decide-1' in row['finding_ids']
                           for row in read['review']['decision_queue'])
                request = {'expected_patient_id': 42, 'expected_edit_count': 0,
                    'expected_master_revision': read['result']['__meta']['presentation']['master_revision'],
                    'critical_safety_acknowledged': False, 'note': 'Reviewed synthetic finding fixture.'}
                stop = {**request, 'finding_dispositions': [{'finding_id': 'f-decide-1', 'disposition': 'stopped'}]}
                refused = client.post('/api/plans/jobs/' + read['job_id'] + '/approve-activate', json=stop)
                assert refused.status_code == 409 and refused.json()['reason'] == 'FINDING_STOPPED'
                item['stop_negative'] = {'request': stop, 'response': {'status': 409, 'body': refused.json()}}
                acknowledge = {**request, 'finding_dispositions': [{'finding_id': 'f-decide-1',
                    'disposition': 'acknowledged', 'note': 'Supervision arranged with the ward physio.'}]}
                approved = client.post('/api/plans/jobs/' + read['job_id'] + '/approve-activate', json=acknowledge)
                item.update(approve_request=acknowledge,
                    approve_response={'status': approved.status_code, 'body': approved.json()})
                assert approved.status_code == 201, approved.text
                item['approved_job'] = client.get('/api/plans/jobs/' + read['job_id']).json()
                replay = client.get('/api/plans/jobs/' + read['job_id'] + '/activation')
                assert replay.status_code == 200 and replay.json()['replayed'] is True
                item['activation_response'] = {'status': 200, 'body': replay.json()}
            else:
                edited = editable_copy(read['result'])
                if name == 'required_days_gap':
                    dose = next(row['dose'] for row in read['review']['exercises']
                                if row['path'] == 'phases.0.exercises.2')
                    assert dose['days_per_week']['state'] == 'missing'
                    assert dose['rest_seconds']['state'] == 'not_stated_ok'
                    edited['phases'][0]['exercises'][2]['days_per_week'] = 7
                    item['required_gap_and_optional_rest_proved'] = True
                elif name == 'move_first_exercise':
                    first, second = edited['phases'][0]['exercises'][:2]
                    edited['phases'][0]['exercises'][:2] = [second, first]
                else:
                    edited['phases'][0]['exercises'][0].update(laterality='left', assistance_level='supervised',
                        weight_bearing='PWB', instructions='Stand from the chair without using the hands.',
                        precautions='A chair behind at all times.')
                item.update(edit(read, edited))
                if name == 'required_days_gap':
                    dose = next(row['dose'] for row in item['edited_job']['review']['exercises']
                                if row['path'] == 'phases.0.exercises.2')
                    assert dose['days_per_week']['state'] == 'stated' and dose['days_per_week']['value'] == 7
                elif name == 'move_first_exercise':
                    before_names = [row['name'] for row in read['result']['phases'][0]['exercises']]
                    after_names = [row['name'] for row in item['edited_job']['result']['phases'][0]['exercises']]
                    assert after_names == [before_names[1], before_names[0], *before_names[2:]]
                else:
                    actual = item['edited_job']['result']['phases'][0]['exercises'][0]
                    for field in ('laterality', 'assistance_level', 'weight_bearing', 'instructions', 'precautions'):
                        assert actual[field] == edited['phases'][0]['exercises'][0][field]
        except Exception as error:
            errors.append({'variant': name, 'exception_class': type(error).__name__, 'message': str(error)[:1600]})
        Path('/proof-logs/browser-extra-variant-exchanges.json').write_text(json.dumps(
            {'schema': 'uzcure-browser-extra-variant-exchanges/1', 'synthetic': True, 'variants': results,
             'variant_errors': errors, 'provenance': {'backend_commit': BACKEND,
                 'input_sha256': hashlib.sha256(INPUT.read_bytes()).hexdigest(),
                 'completion_sha256': hashlib.sha256(COMPLETIONS.read_bytes()).hexdigest(),
                 'producer_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                 'captured_at': datetime.now(timezone.utc).isoformat()}}, ensure_ascii=False, indent=2) + '\n')
    with SessionLocal() as db:
        assert db.execute(text('SELECT count(*) FROM plan_generation_calls')).scalar_one() == 0
    assert not errors, errors
