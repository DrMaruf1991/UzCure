"""Actual GET route, using the captured canary's numeric stored summary/rows."""

import json
from copy import deepcopy
from pathlib import Path

import pytest
from sqlalchemy import event

from tests.features.plan_generation.api.test_poll_is_cheap import api as _api_fixture, _counting
from tests.unit.test_durable_usage_exact_costs import captured_usage
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_job import PlanGenerationJob

api = _api_fixture


def seed(factory, *, gap=None, unknown_call=False):
    calls, _ = captured_usage()
    prior = json.loads(
        (Path(__file__).resolve().parents[3] / "fixtures/canary_92de_prior_usage.json").read_text(encoding="utf-8")
    )
    if gap:
        prior["unattributed"][gap[0]] = gap[1]
    with factory() as db:
        row = db.get(PlanGenerationJob, "poll-job")
        row.status = "succeeded"
        row.stage_usage_json = prior
        row.input_tokens = sum(r["input_tokens"] for r in calls)
        row.output_tokens = sum(r["output_tokens"] for r in calls)
        row.estimated_cost_usd = "0.698258"
        for index, call in enumerate(calls):
            values = deepcopy(call)
            values.pop("id", None)
            if unknown_call and index == 0:
                values.update(
                    input_tokens=None,
                    output_tokens=None,
                    estimated_cost_usd=None,
                    outcome="provider_error",
                )
            db.add(PlanGenerationCall(job_id="poll-job", prompt_sha=f"captured-{index}", **values))
        db.commit()
    return prior


def test_live_get_reconciles_old_zero_residual_without_writing_or_extra_queries(api):
    client, engine, factory = api
    prior = seed(factory)
    statements, listener = _counting(engine)
    try:
        response = client.get("/api/plans/jobs/poll-job")
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["cost_is_partial"] is False, body["stage_usage"]
    assert body["unknown_usage_calls"] == 0
    assert "unattributed" not in body["stage_usage"]
    # 7: one statement reads the checkpoint entries' plaintext states (DB-2),
    # replacing the decryption of the whole checkpoint document on every poll.
    assert len([s for s in statements if s.lstrip().upper().startswith("SELECT")]) == 7
    assert not [
        s for s in statements if s.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
    ]
    assert "input_tokens" not in json.dumps(body["stage_usage"])
    assert "estimated_cost_usd" not in json.dumps(body["stage_usage"])
    with factory() as db:
        assert db.get(PlanGenerationJob, "poll-job").stage_usage_json == prior
    statements, listener = _counting(engine)
    try:
        unchanged = client.get(
            "/api/plans/jobs/poll-job", headers={"If-None-Match": response.headers["ETag"]}
        )
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    assert unchanged.status_code == 304
    # A completed document must load its result to revalidate current media
    # authority. This adds one constant read to the running-job 304 path.
    # One more: the checkpoint entries' plaintext states (DB-2), which replaced
    # decrypting the whole checkpoint document inside the job's SELECT.
    selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 4, selects
    assert not any(s.startswith(("SELECT plan_generation_events.", "SELECT plan_generation_calls.")) for s in selects)
    assert not [s for s in statements if s.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))]


def test_live_get_keeps_a_real_unattributed_microdollar(api):
    client, _, factory = api
    seed(factory, gap=("estimated_cost_usd", 0.000001))
    body = client.get("/api/plans/jobs/poll-job").json()
    assert body["cost_is_partial"] is True
    assert "unattributed" in body["stage_usage"]


def test_live_get_keeps_unknown_provider_billing(api):
    client, _, factory = api
    seed(factory, unknown_call=True)
    body = client.get("/api/plans/jobs/poll-job").json()
    assert body["cost_is_partial"] is True
    assert body["unknown_usage_calls"] == 1


def test_live_get_preserves_scalar_only_legacy_usage_as_unknown(api):
    client, _, factory = api
    with factory() as db:
        row = db.get(PlanGenerationJob, "poll-job")
        row.status = "succeeded"
        row.input_tokens = 900
        row.estimated_cost_usd = "0.1500"
        db.commit()
    body = client.get("/api/plans/jobs/poll-job").json()
    assert body["cost_is_partial"] is True
    assert body["unknown_usage_calls"] is None
    assert body["stage_usage"]["unattributed"]["ledger_coverage_incomplete"] is True


@pytest.mark.parametrize(
    "prior",
    [
        {"legacy": {"latency_ms": 100}},
        {"legacy": {"calls": 1, "estimated_cost_usd": 0}},
        {"legacy": {"calls": 0, "cost_is_partial": None, "unknown_usage_calls": None}},
    ],
)
def test_live_get_preserves_unknown_legacy_summary_without_physical_proof(api, prior):
    client, _, factory = api
    with factory() as db:
        row = db.get(PlanGenerationJob, "poll-job")
        row.status = "succeeded"
        row.stage_usage_json = prior
        db.commit()
    body = client.get("/api/plans/jobs/poll-job").json()
    assert body["cost_is_partial"] is None
    assert body["unknown_usage_calls"] is None


def test_old_snapshot_marker_without_rows_cannot_zero_unknown_count(api):
    client, _, factory = api
    with factory() as db:
        row = db.get(PlanGenerationJob, "poll-job")
        row.status = "succeeded"
        row.input_tokens = 10
        row.stage_usage_json = {
            "legacy": {
                "input_tokens": 10,
                "cost_is_partial": True,
                "unknown_usage_calls": None,
                "ledger_snapshot_complete": True,
            }
        }
        db.commit()
    body = client.get("/api/plans/jobs/poll-job").json()
    assert body["cost_is_partial"] is True
    assert body["unknown_usage_calls"] is None
