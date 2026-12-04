"""Isolated PostgreSQL admission after privileged settlement; no provider calls."""
# ruff: noqa: F401,F811
from copy import deepcopy
import pytest
from tests.features.plan_generation.api.test_unresolved_dispatch_admission import (
    _seed_fk_targets, _pg_truncate_between_tests, _disable_rate_limit,
    assigned, client, db_session, post, pytestmark, clear_owned_receipts,
    unresolved, checkpoint_for,
)
from tests.unit.test_candidate_durable_recovery import response
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_event import PlanGenerationEvent
from app.features.plan_generation.infrastructure.historical_settlement import inspect_or_settle


@pytest.mark.parametrize('changed',[False,True])
@pytest.mark.parametrize('terminal',['failed','cancelled'])
def test_only_new_doctor_intent_after_settlement_may_start(client,db_session,changed,terminal):
    job=unresolved(client,db_session)
    row,call=checkpoint_for(db_session,job,policy_mismatch=True)
    call.outcome='completed';call.response_json=response().tool_input
    row.status=terminal
    db_session.commit()
    original=deepcopy(row.candidate_checkpoint_json)
    args=dict(job_id=job,clinic_id=1,patient_id=1,doctor_id=7,operator='qa-operator')
    dry=inspect_or_settle(db_session,**args)
    assert db_session.query(PlanGenerationEvent).filter_by(event_type='historical_dispatch_settled').count()==0
    db_session.rollback()
    inspect_or_settle(db_session,**args,apply=True,expected_proof_hash=dry['review_hash'])
    db_session.commit()
    # Explicit settlement is not authorization to resume the old clinical job.
    refused=client.post(f'/api/plans/jobs/{job}/retry')
    assert refused.status_code==409,refused.text
    old=post(client,'first-provider-intent')
    assert old.json()['job_id']==job
    assert db_session.query(PlanGenerationJob).count()==1
    changes={'case_history_text':'Updated rehabilitation case: stable mobility limitation, revised functional goals and current clinician assessment for a new generation request. The patient wants independent everyday activities and walking with assistance.'} if changed else {}
    fresh=post(client,'explicit-new-intent-after-settlement',**changes)
    assert fresh.status_code==202,fresh.text
    assert fresh.json()['job_id']!=job
    db_session.refresh(row)
    assert row.status==terminal and row.error_code=='CANDIDATE_DISPATCH_UNRESOLVED'
    assert row.candidate_checkpoint_json==original
    assert db_session.query(PlanGenerationCall).filter_by(job_id=job).count()==1


def test_new_intent_after_settlement_still_requires_current_policy(client,db_session,monkeypatch):
    """A settled historical job does not let a new intent run without the current signed policy.
    Admission refuses a fresh intent while the current policy is refused (be8f235): no job is
    created, the worker claims nothing, and the settled job is left as it was."""
    job=unresolved(client,db_session)
    row,call=checkpoint_for(db_session,job,policy_mismatch=True)
    call.outcome='completed';call.response_json=response().tool_input;db_session.commit()
    args=dict(job_id=job,clinic_id=1,patient_id=1,doctor_id=7,operator='qa-operator')
    dry=inspect_or_settle(db_session,**args)
    inspect_or_settle(db_session,**args,apply=True,expected_proof_hash=dry['review_hash'])
    db_session.commit()
    def unavailable(): raise ValueError('approval required')
    monkeypatch.setattr('app.features.plan_generation.infrastructure.configured_policy.require_generation_policy',unavailable)
    fresh=post(client,'policy-refusal-after-settlement')
    assert fresh.status_code==503,fresh.text
    assert fresh.json()['error']['code']=='CLINICAL_POLICY_NOT_APPROVED'
    db_session.expire_all()
    assert db_session.get(PlanGenerationJob,job).error_code=='CANDIDATE_DISPATCH_UNRESOLVED'
    assert db_session.query(PlanGenerationJob).count()==1
    from app.features.plan_generation.jobs import worker
    assert worker._claim_policy() is None and worker._policy_allows_claims() is False


def test_cli_refuses_restricted_postgresql_role(db_session):
    from sqlalchemy import text
    from app.scripts.settle_historical_generation import require_operator
    from app.features.plan_generation.infrastructure.historical_settlement import SettlementRefused
    require_operator(db_session)
    # Transactional role creation and SET LOCAL stay within this isolated DB test.
    db_session.execute(text('CREATE ROLE settlement_restricted_test NOSUPERUSER NOBYPASSRLS'))
    db_session.execute(text('SET LOCAL ROLE settlement_restricted_test'))
    with pytest.raises(SettlementRefused,match='privileged_postgresql_operator_required'):
        require_operator(db_session)
    db_session.rollback()


def test_concurrent_operator_apply_appends_one_event(client,db_session):
    from concurrent.futures import ThreadPoolExecutor
    import threading
    from app.db.database import SessionLocal
    job=unresolved(client,db_session)
    row,call=checkpoint_for(db_session,job,policy_mismatch=True)
    call.outcome='completed';call.response_json=response().tool_input;db_session.commit()
    args=dict(job_id=job,clinic_id=1,patient_id=1,doctor_id=7,operator='qa-operator')
    dry=inspect_or_settle(db_session,**args);db_session.rollback()
    barrier=threading.Barrier(2)
    def apply():
        with SessionLocal() as db:
            barrier.wait(timeout=5)
            result=inspect_or_settle(db,**args,apply=True,expected_proof_hash=dry['review_hash'])
            db.commit()
            return result['already_settled']
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:apply(),range(2)))
    assert sorted(results)==[False,True]
    assert db_session.query(PlanGenerationEvent).filter_by(job_id=job,event_type='historical_dispatch_settled').count()==1
    assert db_session.query(PlanGenerationJob).count()==1
    assert db_session.query(PlanGenerationCall).count()==1


@pytest.fixture(autouse=True)
def settlement_authority(db_session, _pg_truncate_between_tests):
    from tests.frozen_settlement_authority import (
        install_generation_settlement_authority,
        remove_generation_settlement_authority,
    )
    install_generation_settlement_authority(db_session.connection())
    db_session.commit()
    yield
    # Disposable-test cleanup only: the production trigger is append-only,
    # including for operators, while the shared fixture deletes test rows.
    db_session.rollback()
    remove_generation_settlement_authority(db_session.connection())
    db_session.commit()
