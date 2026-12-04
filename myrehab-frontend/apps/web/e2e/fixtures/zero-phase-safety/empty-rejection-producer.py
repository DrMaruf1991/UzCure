"""One explicitly synthetic no-question case, captured through real PG owners."""
from datetime import datetime, timezone
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import uuid

import pytest
from sqlalchemy import text

from tests.features.plan_generation.api import review_route_harness as harness
from tests.features.plan_generation.api import test_approval as approval
from tests.features.plan_generation.contract.scenarios import Scenario, plan, result_of


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(approval, '_TEST_PATIENT_ID', 42)
    monkeypatch.setattr(approval, '_TEST_CLINIC_ID', harness.CLINIC_ID)
    approval._disable_rate_limit.__wrapped__(monkeypatch)
    seeded = approval._seed_fk_targets.__wrapped__()
    next(seeded)
    seeded.close()
    owned = approval.client.__wrapped__(monkeypatch)
    yield next(owned)
    owned.close()


def test_export_zero_phase_no_question_refusal_and_rejection(client):
    from app.db.database import SessionLocal
    from app.models.plan_generation_job import PlanGenerationJob
    from app.features.plan_generation.domain.entities import GeneratedPlan

    reason = 'No clinically meaningful rehabilitation question was supplied.'
    source = plan({'plan_metadata.patient_id': '42', 'plan_metadata.patient_name': 'Synthetic no-question case',
        'plan_metadata.diagnosis_short': '', 'plan_metadata.start_date': None,
        'plan_metadata.total_duration_weeks': None, 'plan_metadata.post_discharge_cap_weeks': 0,
        'plan_metadata.post_discharge_note': ''}, verdict='insufficient_information',
        abstention_reason=reason, phases=[], safety_alerts=[], __meta={})
    GeneratedPlan.model_validate(source)
    result = result_of(Scenario('zero_phase_no_question_patient42', source, first='DRAFT_HAS_NO_PLAN'))
    job_id = uuid.uuid4().hex
    harness.add_job(SessionLocal, job_id=job_id, patient_id=42, result=result,
                    request_payload={'output_language': 'en'}, edit_count=0)
    response = client.get('/api/plans/jobs/' + job_id)
    assert response.status_code == 200
    before = response.json()
    assert before['patient_id'] == 42 and before['edit_count'] == 0
    assert before['result']['phases'] == []
    assert not before['review']['readiness']['ready_for_decision']
    assert 'DRAFT_HAS_NO_PLAN' in [row['reason'] for row in before['review']['readiness']['blockers']]
    request = {'expected_patient_id': 42, 'expected_edit_count': 0,
        'expected_master_revision': before['result']['__meta']['presentation']['master_revision'],
        'critical_safety_acknowledged': False, 'finding_dispositions': []}
    refused = client.post('/api/plans/jobs/' + job_id + '/approve-activate', json=request)
    assert refused.status_code == 409 and refused.json()['reason'] == 'DRAFT_HAS_NO_PLAN'
    reject_request = {'reason': 'No executable programme exists; return to the treating team for the rehabilitation question.'}
    rejected = client.post('/api/plans/jobs/' + job_id + '/reject', json=reject_request)
    assert rejected.status_code == 200 and rejected.json()['status'] == 'rejected'
    closed = client.get('/api/plans/jobs/' + job_id)
    assert closed.status_code == 200 and closed.json()['status'] == 'rejected'
    activation = client.get('/api/plans/jobs/' + job_id + '/activation')
    assert activation.status_code == 404
    with SessionLocal() as db:
        assert db.execute(text('SELECT count(*) FROM plan_generation_calls')).scalar_one() == 0
        assert db.execute(text('SELECT count(*) FROM plan_activation_receipts')).scalar_one() == 0
        assert db.execute(text('SELECT count(*) FROM rehab_plans')).scalar_one() == 0
        assert db.get(PlanGenerationJob, job_id).rejection_reason == reject_request['reason']
    paths = ['tests/independence/test_export_long_empty_rejection.py',
             'tests/features/plan_generation/contract/scenarios.py',
             'tests/features/plan_generation/contract/synthetic_presentations.py',
             'app/features/plan_generation/application/approval_use_case.py',
             'app/features/plan_generation/application/approval_readiness.py',
             'app/features/plan_generation/api/routes.py']
    exchange = {'schema': 'uzcure-zero-phase-safety-exchange/1', 'synthetic': True,
        'source_input': source, 'succeeded_job': before,
        'approve_request': request, 'approve_response': {'status': 409, 'body': refused.json()},
        'reject_request': reject_request, 'reject_response': {'status': 200, 'body': rejected.json()},
        'rejected_job': closed.json(), 'activation_response': {'status': 404, 'body': activation.json()},
        'provenance': {'backend_commit': 'acf7f21982674812a8dd8a60ccf6678ddb635915',
            'source_sha256': {name: hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in paths},
            'provider_calls': 0, 'persisted_plans': 0, 'activation_receipts': 0,
            'captured_at': datetime.now(timezone.utc).isoformat(),
            'locale_evidence': 'English clinical source; other locale markers are structural test data only.'}}
    Path('/proof-logs/zero-phase-safety-exchange.json').write_text(json.dumps(exchange, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def test_export_long_default_optional_reason_rejection(client):
    from app.db.database import SessionLocal
    from app.models.plan_generation_job import PlanGenerationJob
    from tests.independence.test_export_legacy_owner_variants import current_result, put

    inputs_path = Path('tests/independence/legacy-owner-inputs.json')
    completions_path = Path('tests/independence/legacy-owner-completions.json')
    inputs = json.loads(inputs_path.read_text(encoding='utf-8'))
    completions = json.loads(completions_path.read_text(encoding='utf-8'))
    source = deepcopy(inputs['default_job']['result'])
    for path, value in completions['variants']['default_job'].items():
        put(source, path, value)
    assert len(source['phases']) == 3
    assert sum(len(phase['exercises']) for phase in source['phases']) == 5
    source['plan_metadata']['patient_id'] = '42'
    result = current_result(source)
    job_id = uuid.uuid4().hex
    harness.add_job(SessionLocal, job_id=job_id, patient_id=42, result=result,
                    request_payload={'output_language': 'en'}, edit_count=0)
    read = client.get('/api/plans/jobs/' + job_id)
    assert read.status_code == 200
    before = read.json()
    assert before['patient_id'] == 42 and before['edit_count'] == 0
    assert len(before['result']['phases']) == 3
    assert sum(len(phase['exercises']) for phase in before['result']['phases']) == 5
    request = {}
    answer = client.post('/api/plans/jobs/' + job_id + '/reject', json=request)
    assert answer.status_code == 200 and answer.json()['status'] == 'rejected'
    closed = client.get('/api/plans/jobs/' + job_id)
    assert closed.status_code == 200 and closed.json()['status'] == 'rejected'
    activation = client.get('/api/plans/jobs/' + job_id + '/activation')
    assert activation.status_code == 404
    with SessionLocal() as db:
        assert db.execute(text('SELECT count(*) FROM plan_generation_calls')).scalar_one() == 0
        assert db.execute(text('SELECT count(*) FROM plan_activation_receipts')).scalar_one() == 0
        assert db.execute(text('SELECT count(*) FROM rehab_plans')).scalar_one() == 0
        assert db.get(PlanGenerationJob, job_id).rejection_reason in ('', None)
    paths = ['tests/independence/test_export_long_empty_rejection.py',
        'tests/independence/test_export_legacy_owner_variants.py',
        'app/features/plan_generation/application/approval_use_case.py',
        'app/features/plan_generation/application/plan_presentations.py',
        'app/features/plan_generation/api/routes.py']
    exchange = {'schema': 'uzcure-long-rejection-exchange/1', 'synthetic': True,
        'source_input': source, 'declared_completions': completions['variants']['default_job'],
        'succeeded_job': before, 'reject_request': request,
        'reject_response': {'status': 200, 'body': answer.json()}, 'rejected_job': closed.json(),
        'activation_response': {'status': 404, 'body': activation.json()},
        'provenance': {'backend_commit': 'acf7f21982674812a8dd8a60ccf6678ddb635915',
            'source_sha256': {name: hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in paths},
            'input_sha256': hashlib.sha256(inputs_path.read_bytes()).hexdigest(),
            'completion_sha256': hashlib.sha256(completions_path.read_bytes()).hexdigest(),
            'provider_calls': 0, 'persisted_plans': 0, 'activation_receipts': 0,
            'captured_at': datetime.now(timezone.utc).isoformat()}}
    Path('/proof-logs/long-rejection-exchange.json').write_text(
        json.dumps(exchange, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
