"""Historical completion is distinct from current-policy replay permission."""
from copy import deepcopy
import pytest
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_event import PlanGenerationEvent
from app.features.plan_generation.infrastructure.historical_settlement import (
    EVENT, SettlementRefused, inspect_or_settle, is_historically_settled,
)
from app.features.plan_generation.infrastructure.candidate_checkpoint import reconciled_pending_document
from app.features.plan_generation.infrastructure.unresolved_dispatch import unresolved_patient_job
from tests.unit.test_pending_dispatch_reconciliation import pending_job


def run(db,job,**extra):
    return inspect_or_settle(db,job_id=job.id,clinic_id=job.clinic_id,
                            patient_id=job.patient_id,doctor_id=job.doctor_id,
                            operator='qa-operator',**extra)


def test_receipt_settlement_releases_only_historical_block_not_clinical_replay(pending_job):
    db,job,call=pending_job
    doc=deepcopy(job.candidate_checkpoint_json)
    doc['identity']['contract_hash']='retired-contract'
    job.candidate_checkpoint_json=doc
    job.error_code='CANDIDATE_DISPATCH_UNRESOLVED'
    db.flush()
    before=(deepcopy(doc),job.status,job.error_code,deepcopy(call.response_json),call.outcome)
    dry=run(db,job)
    assert db.query(PlanGenerationEvent).count()==0
    assert unresolved_patient_job(db,patient_id=1,clinic_id=2) is not None
    assert reconciled_pending_document(db,job,policy_hash='new-policy') is None
    applied=run(db,job,apply=True,expected_proof_hash=dry['review_hash'])
    assert applied['applied'] and not applied['generation_started']
    assert unresolved_patient_job(db,patient_id=1,clinic_id=2) is None
    from app.features.plan_generation.infrastructure.request_receipts import _patient_in_flight
    assert _patient_in_flight(db,patient_id=1,clinic_id=2) is None
    assert reconciled_pending_document(db,job,policy_hash='new-policy') is None
    assert before==(job.candidate_checkpoint_json,job.status,job.error_code,call.response_json,call.outcome)
    again=run(db,job,apply=True,expected_proof_hash=dry['review_hash'])
    assert again['already_settled'] and db.query(PlanGenerationEvent).count()==1


@pytest.mark.parametrize('mismatch',['job_id','patient_id','clinic_id','doctor_id','request_hash',
    'prompt','stage','floor','missing_floor','schema','pending','timeout','missing_sibling',
    'untracked_pending','untracked_completed','ambiguous_receipt'])
def test_unknown_or_wrongly_bound_receipts_cannot_settle(pending_job,mismatch):
    db,job,call=pending_job
    doc=deepcopy(job.candidate_checkpoint_json)
    record=doc['entries']['llm:author_grounded_rehabilitation_plan:original']
    if mismatch in {'job_id','patient_id','clinic_id','doctor_id','request_hash'}: doc['identity'][mismatch]='different'
    elif mismatch=='prompt': call.prompt_sha='different'
    elif mismatch=='stage': call.stage='verify_complete_artifact'
    elif mismatch=='floor': record['episode_floor']=call.id
    elif mismatch=='missing_floor': del record['episode_floor']
    elif mismatch=='schema': call.response_json={'wrong':'schema'}
    elif mismatch in {'pending','timeout'}: call.outcome=mismatch
    elif mismatch=='missing_sibling': doc['entries']['llm:verify_complete_artifact:missing']={**record,'stage':'verify_complete_artifact','prompt_sha':'other'}
    else:
        db.add(PlanGenerationCall(job_id=job.id,stage=call.stage if mismatch=='ambiguous_receipt' else 'orphan',
              prompt_sha=call.prompt_sha,outcome='pending' if mismatch=='untracked_pending' else 'completed',
              response_json=deepcopy(call.response_json)))
    job.candidate_checkpoint_json=doc
    db.flush()
    with pytest.raises(SettlementRefused): run(db,job,apply=True,expected_proof_hash='untrusted')
    assert db.query(PlanGenerationEvent).count()==0


@pytest.mark.parametrize('change',['checkpoint','receipt','request','pending','forged_event'])
def test_settlement_event_is_never_accepted_without_revalidation(pending_job,change):
    db,job,call=pending_job
    dry=run(db,job)
    run(db,job,apply=True,expected_proof_hash=dry['review_hash'])
    assert is_historically_settled(db,job)
    if change=='checkpoint':
        doc=deepcopy(job.candidate_checkpoint_json);doc['identity']['policy_hash']='changed';job.candidate_checkpoint_json=doc
    elif change=='receipt': call.response_json={**call.response_json,'extra':'tampered'}
    elif change=='request': job.request_hash='new-request'
    elif change=='pending': call.outcome='pending'
    elif change=='forged_event':
        event=db.query(PlanGenerationEvent).filter_by(event_type=EVENT).one();event.meta={'proof':{'replay_authorized':False}}
    db.flush()
    assert not is_historically_settled(db,job)
    assert unresolved_patient_job(db,patient_id=1,clinic_id=2) is not None


def test_stale_dry_run_and_wrong_scope_refuse(pending_job):
    db,job,_=pending_job
    with pytest.raises(SettlementRefused,match='reviewed_proof_changed'):
        run(db,job,apply=True,expected_proof_hash='stale')
    with pytest.raises(SettlementRefused,match='job_identity_mismatch'):
        inspect_or_settle(db,job_id=job.id,clinic_id=999,patient_id=1,doctor_id=3,operator='qa')
    assert db.query(PlanGenerationEvent).count()==0


def test_changed_receipt_invalidates_the_operator_review_even_with_same_checkpoint(pending_job):
    db,job,call=pending_job
    dry=run(db,job)
    call.reservation_token='a' * 32
    db.flush()
    assert run(db,job)['proof']['checkpoint_hash']==dry['proof']['checkpoint_hash']
    with pytest.raises(SettlementRefused,match='reviewed_proof_changed'):
        run(db,job,apply=True,expected_proof_hash=dry['review_hash'])
    assert db.query(PlanGenerationEvent).count()==0


def test_complete_sibling_direct_reference_and_episode_upper_boundary(pending_job):
    db,job,call=pending_job
    from app.features.plan_generation.application.generation_condition import MANUAL_RETRY_EVENT
    sibling=PlanGenerationCall(job_id=job.id,stage='assess_patient_context',prompt_sha='assessment',
                              outcome='completed',response_json=deepcopy(call.response_json))
    db.add(sibling);db.flush()
    doc=deepcopy(job.candidate_checkpoint_json)
    rec=doc['entries']['llm:author_grounded_rehabilitation_plan:original']
    doc['entries']['llm:assess_patient_context:done']={**rec,'state':'complete',
        'stage':'assess_patient_context','prompt_sha':'assessment','call_id':sibling.id}
    del doc['entries']['llm:assess_patient_context:done']['episode_floor']
    job.candidate_checkpoint_json=doc;db.flush()
    assert run(db,job)['proof']['receipt_ids']==[call.id,sibling.id]
    # A checkpoint before a manual retry cannot claim a later episode's receipt.
    db.add(PlanGenerationEvent(job_id=job.id,from_state='failed',to_state='queued',
        event_type=MANUAL_RETRY_EVENT,meta={'call_floor':call.id-1}))
    # Add a distinct later floor at the original receipt boundary, and point
    # the pending dispatch to the later assessment receipt with the same shape.
    db.add(PlanGenerationEvent(job_id=job.id,from_state='failed',to_state='queued',
        event_type=MANUAL_RETRY_EVENT,meta={'call_floor':call.id}))
    changed=deepcopy(doc)
    changed['entries']['llm:author_grounded_rehabilitation_plan:original']['prompt_sha']='later'
    call.prompt_sha='unreferenced'
    sibling.stage='author_grounded_rehabilitation_plan';sibling.prompt_sha='later'
    job.candidate_checkpoint_json=changed;db.flush()
    with pytest.raises(SettlementRefused): run(db,job)


def test_new_unknown_job_still_blocks_and_active_job_prevents_apply(pending_job):
    from app.models.plan_generation_job import PlanGenerationJob
    db,job,_=pending_job
    dry=run(db,job)
    run(db,job,apply=True,expected_proof_hash=dry['review_hash'])
    new=PlanGenerationJob(id='another',patient_id=1,clinic_id=2,doctor_id=3,
        request_hash='other',request_payload={},status='failed',error_code='CANDIDATE_DISPATCH_UNRESOLVED')
    db.add(new);db.flush()
    # A code with no reserved call names nothing that could have been sent (no
    # row, no dispatch), so it holds nobody; it used to hold the patient forever.
    assert unresolved_patient_job(db,patient_id=1,clinic_id=2) is None
    # A reserved call of that job that may still be in flight holds the patient
    # whatever another job's settlement says.
    db.add(PlanGenerationCall(job_id='another',stage='assess_patient_context',outcome='pending'))
    db.flush()
    assert unresolved_patient_job(db,patient_id=1,clinic_id=2)[0]=='another'
    new.status='queued';db.flush()
    with pytest.raises(SettlementRefused,match='newer_or_active_intent'): run(db,job)


@pytest.fixture(autouse=True)
def explicit_unit_operator_attribution(pending_job):
    # SQLite unit tests isolate proof matching only. Real SQL-role authority is
    # exercised by PostgreSQL tests; this listener is not production logic.
    from sqlalchemy import event
    db, _job, _call = pending_job
    def attest(session, _context, _instances):
        for item in session.new:
            if isinstance(item, PlanGenerationEvent) and item.event_type == EVENT:
                item.settlement_db_role = 'unit-test-operator'
                item.settlement_session_role = 'unit-test-session'
    event.listen(db, 'before_flush', attest)
    yield
    event.remove(db, 'before_flush', attest)
