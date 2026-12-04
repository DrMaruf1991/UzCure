"""Unknown paid work cannot be repeated through a new intent or edited case."""
# ruff: noqa: F401,F811
import asyncio

import pytest
from sqlalchemy import text

from tests.features.plan_generation.api.test_generation_request_receipts import (
    _seed_fk_targets, _pg_truncate_between_tests, _disable_rate_limit,
    assigned, client, db_session, post, pytestmark,
)
from app.models.plan_generation_call import PlanGenerationCall
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.infrastructure.request_receipts import enqueue_submission, PatientGenerationInFlight
from app.services.generation_episode import GenerationEpisodeInFlight


@pytest.fixture(autouse=True)
def clear_owned_receipts(db_session, _pg_truncate_between_tests):
    db_session.info["owned_paid_jobs"] = []
    yield
    db_session.rollback()
    for job in db_session.info["owned_paid_jobs"]:
        db_session.query(PlanGenerationCall).filter_by(job_id=job).delete()
    db_session.commit()


def unresolved(client, db_session, *, code="CANDIDATE_DISPATCH_UNRESOLVED"):
    first = post(client, "first-provider-intent")
    assert first.status_code == 202, first.text
    job = first.json()["job_id"]
    db_session.info["owned_paid_jobs"].append(job)
    db_session.execute(text("UPDATE plan_generation_jobs SET status='failed',error_code=:code WHERE id=:job"), {"code":code,"job":job})
    db_session.add(PlanGenerationCall(job_id=job,attempt_no=1,call_index=0,stage="assess_patient_context",outcome="pending"))
    db_session.commit()
    return job


@pytest.mark.parametrize("changed", [False, True])
@pytest.mark.parametrize("code", ["CANDIDATE_DISPATCH_UNRESOLVED", "CANDIDATE_TECHNICAL_FAILURE:DISPATCH_UNRESOLVED", "PROCESS_RESTART"])
def test_new_intent_never_joins_an_ended_job_while_its_request_may_be_in_flight(client, db_session, changed, code):
    # The reserved request is `pending` and records no deadline: it may be in
    # flight until the longest provider ceiling has passed. The ended job used
    # to answer the new intent (200 joined / 202 replayed, audit C probe C8).
    unresolved(client,db_session,code=code)
    changes = {"case_history_text":"Changed clinical history with a different present concern and revised activity goal. The patient requests an updated complete rehabilitation plan after specialist review."} if changed else {}
    refused = post(client,"different-idempotency-key",**changes)
    assert refused.status_code == 409, refused.text
    # The envelope names the hold itself, so the doctor reads its own sentence and
    # the wait instead of the generic conflict text (handler, structured detail).
    assert refused.json()["error"]["code"] == "CANDIDATE_DISPATCH_UNRESOLVED", refused.text
    assert not refused.json()["error"]["message"].startswith("{"), refused.text
    assert int(refused.headers["retry-after"]) > 0
    assert db_session.execute(text("SELECT count(*) FROM plan_generation_jobs")).scalar() == 1
    assert db_session.execute(text("SELECT count(*) FROM plan_generation_episodes")).scalar() == 1


def test_direct_writer_cannot_bypass_unresolved_patient(client,db_session):
    unresolved(client,db_session)
    with pytest.raises(GenerationEpisodeInFlight):
        asyncio.run(SqlJobRepo(db_session).create(doctor_id=7,clinic_id=1,
            request_payload={"patient_id":1},request_hash="changed-direct",fresh_submission=True))
    assert db_session.execute(text("SELECT count(*) FROM plan_generation_jobs")).scalar() == 1
    assert db_session.execute(text("SELECT count(*) FROM plan_generation_episodes")).scalar() == 1


def test_other_doctor_cannot_obtain_unresolved_job_identity(client,db_session):
    job = unresolved(client,db_session)
    async def prepare(): return {"patient_id":1}, "other-doctor-payload"
    with pytest.raises(PatientGenerationInFlight) as caught:
        asyncio.run(enqueue_submission(db_session,doctor_id=8,clinic_id=1,
            idempotency_key="other-doctor",client_request_hash="other-request",prepare_payload=prepare))
    assert job not in str(caught.value)
    assert db_session.execute(text("SELECT count(*) FROM plan_generation_jobs")).scalar() == 1


def checkpoint_for(db_session, job, *, policy_mismatch=False):
    from app.models.plan_generation_job import PlanGenerationJob
    from app.features.plan_generation.infrastructure.candidate_checkpoint import SqlCandidateCheckpoint
    from app.features.plan_generation.infrastructure.configured_policy import load_configured_policy
    from tests.unit.test_candidate_durable_recovery import SCHEMA
    row = db_session.get(PlanGenerationJob,job)
    policy = "obsolete-policy" if policy_mismatch else load_configured_policy().policy_hash()
    cp = SqlCandidateCheckpoint(subject={"job_id":job,"patient_id":1,"clinic_id":1,"doctor_id":7}, policy_hash=policy,worker_id="")
    document = cp._document(row)
    document["entries"] = {"llm:assess_patient_context:original": {
        "state":"pending","stage":"assess_patient_context","prompt_sha":"sent",
        "schema":SCHEMA,"episode_floor":0,"attempts":1}}
    row.candidate_checkpoint_json = document
    call = db_session.query(PlanGenerationCall).filter_by(job_id=job).one()
    call.prompt_sha = "sent"
    db_session.commit()
    return row, call


def test_unknown_retry_refuses_and_exact_late_receipt_resumes_same_job(client, db_session):
    from copy import deepcopy
    from tests.unit.test_candidate_durable_recovery import response
    from app.models.plan_generation_event import PlanGenerationEvent
    job = unresolved(client,db_session)
    row,call = checkpoint_for(db_session,job)
    original = deepcopy(row.candidate_checkpoint_json)
    before = client.get(f"/api/plans/jobs/{job}")
    assert before.status_code == 200, before.text
    assert before.json()["retryable"] is False
    refused = client.post(f"/api/plans/jobs/{job}/retry")
    assert refused.status_code == 409, refused.text
    db_session.refresh(row)
    assert row.status == "failed" and row.candidate_checkpoint_json == original
    assert db_session.query(PlanGenerationEvent).filter_by(job_id=job,event_type="manual_retry").count() == 0
    call.outcome = "completed"
    call.response_json = response().tool_input
    call.tokens_in, call.tokens_out = 100,50
    db_session.commit()
    after = client.get(f"/api/plans/jobs/{job}")
    assert after.status_code == 200, after.text
    assert after.json()["retryable"] is True
    assert after.headers["etag"] != before.headers["etag"]
    accepted = client.post(f"/api/plans/jobs/{job}/retry")
    assert accepted.status_code == 202, accepted.text
    db_session.refresh(row)
    assert row.status == "queued"
    record = row.candidate_checkpoint_json["entries"]["llm:assess_patient_context:original"]
    assert record["state"] == "complete" and record["call_id"] == call.id
    assert db_session.query(PlanGenerationCall).filter_by(job_id=job).count() == 1
    event = db_session.query(PlanGenerationEvent).filter_by(job_id=job,event_type="manual_retry").one()
    assert event.meta["late_receipts_reconciled"] is True


@pytest.mark.parametrize("mismatch", ["policy", "extra_pending", "bad_response", "missing_checkpoint"])
def test_late_receipt_without_complete_current_proof_cannot_retry(client,db_session,mismatch):
    from tests.unit.test_candidate_durable_recovery import response
    job=unresolved(client,db_session)
    row,call=checkpoint_for(db_session,job,policy_mismatch=mismatch=="policy")
    call.outcome="completed"
    call.response_json = {"wrong":"response"} if mismatch=="bad_response" else response().tool_input
    if mismatch=="extra_pending":
        db_session.add(PlanGenerationCall(job_id=job,attempt_no=1,call_index=1,stage="assess_patient_context",outcome="pending"))
    if mismatch=="missing_checkpoint": row.candidate_checkpoint_json=None
    db_session.commit()
    visible=client.get(f"/api/plans/jobs/{job}")
    assert visible.status_code==200,visible.text
    assert visible.json()["retryable"] is False
    refused=client.post(f"/api/plans/jobs/{job}/retry")
    assert refused.status_code==409,refused.text
    db_session.refresh(row)
    assert row.status=="failed"


def test_pending_checkpoint_without_reservation_was_never_sent_and_holds_no_patient(client,db_session):
    # No reservation row, no request (call_recorder's write-ahead reservation):
    # the pending entry is not uncertain (audit C, R5-02).
    job=unresolved(client,db_session,code="PROCESS_RESTART")
    checkpoint_for(db_session,job)
    db_session.query(PlanGenerationCall).filter_by(job_id=job).delete()
    db_session.commit()
    assert client.get(f"/api/plans/jobs/{job}").json()["retryable"] is True
    fresh=post(client,"changed-no-ledger",case_history_text="Updated complete rehabilitation history describing stable function and current limitations. The doctor has updated daily activity goals after reviewing the patient with their family today.")
    assert fresh.status_code==202 and fresh.json()["job_id"]!=job,fresh.text
    # The ended job is not resumed beside the patient's newer generation.
    assert client.post(f"/api/plans/jobs/{job}/retry").status_code==409


@pytest.mark.parametrize("has_pending", [True, False])
def test_cancel_preserves_authority_and_surfaces_unknown_before_new_generation(client,db_session,has_pending):
    from app.models.plan_generation_job import PlanGenerationJob
    job=unresolved(client,db_session)
    row=db_session.get(PlanGenerationJob,job)
    row.status="running"
    row.error_code=None
    if not has_pending:
        db_session.query(PlanGenerationCall).filter_by(job_id=job).delete()
    db_session.commit()
    cancelled=client.delete(f"/api/plans/jobs/{job}")
    assert cancelled.status_code==200,cancelled.text
    again=post(client,"intent-after-cancel")
    if has_pending:
        assert again.status_code==409,again.text
        assert "CANDIDATE_DISPATCH_UNRESOLVED" in again.text
        assert db_session.query(PlanGenerationJob).count()==1
    else:
        assert again.status_code==202 and again.json()["job_id"]!=job,again.text
    db_session.refresh(row)
    assert row.status=="cancelled"
    assert client.post(f"/api/plans/jobs/{job}/retry").status_code==409


@pytest.mark.parametrize("recorded", [1,6])
@pytest.mark.parametrize("code", ["CANDIDATE_TECHNICAL_FAILURE", "CONTRACT_CHANGED"])
def test_generic_failure_late_receipt_preserves_all_confirmed_work_and_budget(client,db_session,recorded,code):
    from copy import deepcopy
    from tests.unit.test_candidate_durable_recovery import response
    from app.models.plan_generation_event import PlanGenerationEvent
    job=unresolved(client,db_session,code=code)
    row,call=checkpoint_for(db_session,job)
    document=deepcopy(row.candidate_checkpoint_json)
    pending=document["entries"].pop("llm:assess_patient_context:original")
    pending["stage"]="author_grounded_rehabilitation_plan"
    document["entries"]={
        "llm:author_grounded_rehabilitation_plan:original":pending,
        "llm:assess_patient_context:confirmed":{"state":"complete","response":response().tool_input},
        "llm:verify_complete_artifact:confirmed":{"state":"complete","response":response().tool_input},
        "evidence:confirmed":{"state":"complete","value":{"source":"retained"}},
    }
    row.candidate_checkpoint_json=document
    row.progress_step="author_grounded_rehabilitation_plan"
    call.stage="author_grounded_rehabilitation_plan"
    call.outcome="completed"
    call.response_json=response().tool_input
    for i in range(1,recorded):
        db_session.add(PlanGenerationCall(job_id=job,attempt_no=1,call_index=i,
            stage="assess_patient_context",outcome="completed",prompt_sha=f"other-{i}"))
    db_session.commit()
    visible=client.get(f"/api/plans/jobs/{job}")
    assert visible.status_code==200 and visible.json()["retryable"] is True,visible.text
    record=asyncio.run(SqlJobRepo(db_session).get(job_id=job,doctor_id=7,clinic_id=1))
    assert record.retry_minimum_calls==0
    accepted=client.post(f"/api/plans/jobs/{job}/retry")
    assert accepted.status_code==202,accepted.text
    db_session.refresh(row)
    after=row.candidate_checkpoint_json["entries"]
    assert set(after)==set(document["entries"])
    assert after["llm:author_grounded_rehabilitation_plan:original"]["state"]=="complete"
    assert after["llm:author_grounded_rehabilitation_plan:original"]["call_id"]==call.id
    for key in set(after)-{"llm:author_grounded_rehabilitation_plan:original"}:
        assert after[key]==document["entries"][key]
    event=db_session.query(PlanGenerationEvent).filter_by(job_id=job,event_type="manual_retry").one()
    assert event.meta["reset_calls"]==[] and event.meta["reset_from"] is None
    assert db_session.query(PlanGenerationCall).filter_by(job_id=job).count()==recorded
