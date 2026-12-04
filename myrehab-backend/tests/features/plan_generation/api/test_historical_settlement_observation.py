"""Settled historical receipts are observations, never clinical replay grants."""

# ruff: noqa: F401,F811
from copy import deepcopy

import pytest

from app.features.plan_generation.infrastructure.historical_settlement import inspect_or_settle
from tests.features.plan_generation.api.test_historical_dispatch_settlement import (
    settlement_authority,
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
from tests.unit.test_candidate_durable_recovery import response


def settled_fixture(client, db_session, terminal="failed"):
    job = unresolved(client, db_session)
    row, call = checkpoint_for(db_session, job, policy_mismatch=True)
    row.status = terminal
    call.outcome = "completed"
    call.response_json = response().tool_input
    db_session.commit()
    before = client.get(f"/api/plans/jobs/{job}")
    assert (
        before.status_code == 200
        and before.json()["condition"]["dispatch_recovery"]["state"] == "unresolved"
    )
    args = {
        "job_id": job,
        "clinic_id": 1,
        "patient_id": 1,
        "doctor_id": 7,
        "operator": "qa-observation",
    }
    dry = inspect_or_settle(db_session, **args)
    inspect_or_settle(db_session, **args, apply=True, expected_proof_hash=dry["review_hash"])
    db_session.commit()
    return job, row, call, before


@pytest.mark.parametrize("terminal", ["failed", "cancelled"])
def test_settled_receipt_get_reports_settlement_without_retry(client, db_session, terminal):
    from app.features.plan_generation.application.generation_condition import generation_condition

    job, row, call, _before = settled_fixture(client, db_session, terminal)
    original = deepcopy(row.candidate_checkpoint_json)
    visible = client.get(f"/api/plans/jobs/{job}")
    assert visible.status_code == 200, visible.text
    body = visible.json()
    observation = body["condition"]["dispatch_recovery"]
    assert observation["state"] == "settled_historical", observation
    assert observation["owner_action"] == "none" and observation["replay_authorized"] is False
    assert observation["checkpoint_pending_calls"] == 1
    assert "dispatch_unresolved" not in body["condition"]["reasons"]
    assert body["retryable"] is not True
    assert generation_condition(db_session, job)["dispatch_recovery"] == observation
    assert client.post(f"/api/plans/jobs/{job}/retry").status_code == 409
    db_session.refresh(row)
    assert row.status == terminal and row.candidate_checkpoint_json == original
    assert call.outcome == "completed"


def test_settlement_invalidates_conditional_status_then_revalidates(client, db_session):
    job, _row, call, before = settled_fixture(client, db_session)
    visible = client.get(
        f"/api/plans/jobs/{job}", headers={"If-None-Match": before.headers["etag"]}
    )
    assert visible.status_code == 200, visible.status_code
    assert visible.headers["etag"] != before.headers["etag"]
    assert visible.json()["condition"]["dispatch_recovery"]["state"] == "settled_historical"
    unchanged = client.get(
        f"/api/plans/jobs/{job}", headers={"If-None-Match": visible.headers["etag"]}
    )
    assert unchanged.status_code == 304
    # Proof must be revalidated, not inferred from mere existence of an event.
    call.response_json = {"not": "the exact attested receipt"}
    db_session.commit()
    invalidated = client.get(
        f"/api/plans/jobs/{job}", headers={"If-None-Match": visible.headers["etag"]}
    )
    assert invalidated.status_code == 200
    assert invalidated.json()["condition"]["dispatch_recovery"]["state"] == "unresolved"
    assert invalidated.headers["etag"] != visible.headers["etag"]


def test_healthy_active_poll_never_queries_historical_settlement(client, db_session, monkeypatch):
    from tests.features.plan_generation.api.test_unresolved_dispatch_admission import post

    def forbidden(*args, **kwargs):
        raise AssertionError("Healthy poll queried historical settlement")

    monkeypatch.setattr(
        "app.features.plan_generation.infrastructure.historical_settlement.is_historically_settled",
        forbidden,
    )
    created = post(client, "healthy-no-settlement-query")
    assert created.status_code == 202
    job = created.json()["job_id"]
    visible = client.get(f"/api/plans/jobs/{job}")
    assert visible.status_code == 200
    assert visible.json()["condition"]["dispatch_recovery"]["state"] == "none_observed"
    assert (
        client.get(
            f"/api/plans/jobs/{job}", headers={"If-None-Match": visible.headers["etag"]}
        ).status_code
        == 304
    )


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_new_pending_receipt_overrides_historical_settlement_observation(status):
    from app.features.plan_generation.application.dispatch_recovery_condition import (
        dispatch_recovery_condition,
    )

    result = dispatch_recovery_condition(
        checkpoint={"entries": {"llm:author:fixture": {"state": "pending"}}},
        status=status,
        error_code="CANDIDATE_DISPATCH_UNRESOLVED",
        historically_settled=True,
        pending_receipts=1,
    )
    assert result["state"] == "unresolved" and result["owner_action"] == "operator_reconciliation"
    assert result["replay_authorized"] is False

def test_current_policy_reconciliation_is_not_masked_by_historical_settlement(
    client, db_session, monkeypatch
):
    from types import SimpleNamespace
    from app.features.plan_generation.application.generation_condition import generation_condition

    job = unresolved(client, db_session)
    row, call = checkpoint_for(db_session, job, policy_mismatch=False)
    call.outcome = "completed"
    call.response_json = response().tool_input
    db_session.commit()
    args = dict(job_id=job, clinic_id=1, patient_id=1, doctor_id=7, operator="qa-current-policy")
    dry = inspect_or_settle(db_session, **args)
    inspect_or_settle(db_session, **args, apply=True, expected_proof_hash=dry["review_hash"])
    db_session.commit()
    before = client.get(f"/api/plans/jobs/{job}")
    assert before.status_code == 200 and before.json()["retryable"] is True
    observation = before.json()["condition"]["dispatch_recovery"]
    assert observation["state"] == "confirmed" and observation["owner_action"] == "doctor_retry", (
        observation
    )
    assert observation["replay_authorized"] is False
    assert generation_condition(db_session, job)["dispatch_recovery"] == observation
    # A changed current policy must invalidate conditional retry observation.
    monkeypatch.setattr(
        "app.features.plan_generation.infrastructure.configured_policy.load_configured_policy",
        lambda: SimpleNamespace(policy_hash=lambda: "different-current-policy"),
    )
    after = client.get(f"/api/plans/jobs/{job}", headers={"If-None-Match": before.headers["etag"]})
    assert after.status_code == 200 and after.headers["etag"] != before.headers["etag"]
    assert after.json()["retryable"] is False
    assert after.json()["condition"]["dispatch_recovery"]["state"] == "settled_historical"
    assert after.json()["condition"]["dispatch_recovery"]["owner_action"] == "none"
