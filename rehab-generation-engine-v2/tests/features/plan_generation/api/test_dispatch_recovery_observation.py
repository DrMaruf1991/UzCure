"""The same durable uncertainty remains visible after transport cancellation."""

# ruff: noqa: F401,F811
import pytest

from tests.features.plan_generation.api.test_unresolved_dispatch_admission import (
    _disable_rate_limit,
    _pg_truncate_between_tests,
    _seed_fk_targets,
    assigned,
    checkpoint_for,
    clear_owned_receipts,
    client,
    db_session,
    pytestmark,
    unresolved,
)


@pytest.mark.parametrize("transport_outcome", ["cancelled", "pending"])
def test_status_observes_pending_checkpoint_independent_of_transport_outcome(
    client, db_session, transport_outcome
):
    job = unresolved(client, db_session)
    _row, call = checkpoint_for(db_session, job)
    call.outcome = transport_outcome
    db_session.commit()
    response = client.get(f"/api/plans/jobs/{job}")
    assert response.status_code == 200, response.text
    condition = response.json()["condition"]
    assert condition["recorded_pending_calls"] == int(transport_outcome == "pending")
    observation = condition.get("dispatch_recovery", {})
    assert observation.get("state") == "unresolved", condition
    assert observation["checkpoint_pending_calls"] == 1
    assert observation["owner_action"] == "operator_reconciliation"
    assert "dispatch_unresolved" in condition["reasons"]
    from app.features.plan_generation.application.generation_condition import generation_condition

    canonical = generation_condition(db_session, job)
    assert canonical["dispatch_recovery"] == observation
    serialized = str(observation)
    assert "sent" not in serialized and "original" not in serialized


def test_late_receipt_observed_as_confirmed_without_settlement_write(client, db_session):
    from copy import deepcopy

    from app.features.plan_generation.application.generation_condition import generation_condition
    from tests.unit.test_candidate_durable_recovery import response

    job = unresolved(client, db_session)
    row, call = checkpoint_for(db_session, job)
    before = deepcopy(row.candidate_checkpoint_json)
    call.outcome = "completed"
    call.response_json = response().tool_input
    db_session.commit()
    visible = client.get(f"/api/plans/jobs/{job}").json()
    observation = visible["condition"]["dispatch_recovery"]
    assert observation["state"] == "confirmed" and observation["owner_action"] == "doctor_retry"
    assert observation["checkpoint_pending_calls"] == 1
    assert visible["condition"]["recorded_pending_calls"] == 0
    assert "dispatch_unresolved" not in visible["condition"]["reasons"]
    assert generation_condition(db_session, job)["dispatch_recovery"] == observation
    db_session.refresh(row)
    assert row.status == "failed" and row.candidate_checkpoint_json == before
