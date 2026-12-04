"""Live 645d case1 call241 was pending while GET called it aborted."""

import pytest
from sqlalchemy import event
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_job import PlanGenerationJob
from tests.features.plan_generation.api.test_poll_is_cheap import api as _api_fixture, _counting

api = _api_fixture


@pytest.mark.parametrize("job_status", ["running", "failed", "cancelled"])
def test_running_poll_distinguishes_pending_complete_and_aborted_requests(api, job_status):
    client, engine, factory = api
    with factory() as db:
        db.get(PlanGenerationJob, "poll-job").status = job_status
        for index, outcome in enumerate(["completed", "cancelled", "pending"]):
            db.add(
                PlanGenerationCall(
                    job_id="poll-job",
                    attempt_no=1,
                    stage="verify_complete_artifact",
                    call_index=index,
                    outcome=outcome,
                    prompt_sha=f"observed-{index}",
                    input_tokens=10 if outcome == "completed" else None,
                    output_tokens=5 if outcome == "completed" else None,
                    estimated_cost_usd="0.01" if outcome == "completed" else None,
                )
            )
        db.commit()
    statements, listener = _counting(engine)
    try:
        response = client.get("/api/plans/jobs/poll-job")
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    assert response.status_code == 200, response.text
    body = response.json()
    usage = body["stage_usage"]["verify_complete_artifact"]
    assert usage["aborted_calls"] == 1, usage
    assert usage["pending_calls"] == 1, usage
    assert usage["calls"] == 1, usage
    assert usage["physical_calls"] == 3, usage
    assert usage["unknown_usage_calls"] == 2, usage
    assert usage["cost_is_partial"] is True
    if job_status != "running":
        assert all(stage["state"] != "running" for stage in body["stage_timeline"])
    # A failed/cancelled job with an unanswered reserved call pays one more read:
    # its dispatch disposition (unresolved_dispatch.dispatch_disposition), which
    # decides whether that possibly-billed call still holds the patient and until
    # when (46c7eb29). Running and succeeded jobs never pay it.
    # +1 for the checkpoint entries' plaintext states (DB-2), which replaced
    # decrypting the whole checkpoint document on every poll.
    expected_selects = 7 if job_status == "running" else 8
    assert len([s for s in statements if s.lstrip().upper().startswith("SELECT")]) == expected_selects
    assert not [
        s for s in statements if s.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
    ]
