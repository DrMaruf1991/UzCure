"""A status read states its limited retained-ledger condition without another query."""

import json

import pytest
from sqlalchemy import event

from app.features.plan_generation.api import routes
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_job import PlanGenerationJob
from tests.features.plan_generation.api.test_poll_is_cheap import api as _api_fixture, _counting

api = _api_fixture


def add_calls(factory, count, stage="assess_patient_context"):
    with factory() as db:
        for index in range(count):
            db.add(
                PlanGenerationCall(
                    job_id="poll-job",
                    stage=stage,
                    attempt_no=1,
                    prompt_sha=f"condition-{index}",
                    outcome="pending",
                )
            )
        db.commit()


@pytest.mark.parametrize("count", [0, 1, 3, 4])
def test_real_route_states_retained_reservation_budget_without_writes_or_more_queries(api, count):
    client, engine, factory = api
    add_calls(factory, count)
    statements, listener = _counting(engine)
    try:
        response = client.get("/api/plans/jobs/poll-job")
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    assert response.status_code == 200
    condition = response.json()["condition"]
    assert condition["scope"] == "retained_call_ledger"
    assert condition["snapshot_state"] == "observed"
    assert condition["reserved_calls"] == count
    # Three generation requests: Assess, Author, Verify (2026-10-09).
    assert condition["physical_call_limit"] == 3
    assert condition["remaining_calls"] == max(0, 3 - count)
    assert condition["physical_budget"] == ("within" if count <= 3 else "exceeded")
    assert condition["stage_ownership"] == "recognized"
    assert condition["recorded_pending_calls"] == count
    assert condition["reasons"] == []
    serialized = json.dumps(condition)
    assert not any(
        key in serialized
        for key in (
            "tokens",
            "model",
            "cost",
            "prompt",
            "understanding",
            "authoring",
            "verification",
        )
    )
    # 7: one statement reads the checkpoint entries' plaintext states (DB-2),
    # replacing the decryption of the whole checkpoint document on every poll.
    assert len([s for s in statements if s.lstrip().upper().startswith("SELECT")]) == 7
    assert not [
        s for s in statements if s.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
    ]
    statements, listener = _counting(engine)
    try:
        unchanged = client.get(
            "/api/plans/jobs/poll-job", headers={"If-None-Match": response.headers["ETag"]}
        )
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    assert unchanged.status_code == 304
    assert unchanged.content == b""
    assert len([s for s in statements if s.lstrip().upper().startswith("SELECT")]) == 2


def test_ledger_read_failure_is_unknown_not_zero_or_clean(api, monkeypatch):
    from app.features.plan_generation.infrastructure.stage_timeline import LedgerRows

    client, _, factory = api
    add_calls(factory, 1)
    monkeypatch.setattr(
        routes, "stage_timeline_rows", lambda *a, **kw: LedgerRows([], read_available=False)
    )
    condition = client.get("/api/plans/jobs/poll-job").json()["condition"]
    assert condition["snapshot_state"] == "unknown"
    assert condition["reserved_calls"] == 1
    assert condition["physical_budget"] == "unknown"
    assert condition["remaining_calls"] is None
    assert condition["recorded_pending_calls"] is None
    assert condition["reasons"] == ["ledger_unavailable"]


def test_separate_read_snapshots_are_not_falsely_certified(api, monkeypatch):
    from app.features.plan_generation.infrastructure.stage_timeline import LedgerRows

    client, _, factory = api
    add_calls(factory, 1)
    monkeypatch.setattr(
        routes, "stage_timeline_rows", lambda *a, **kw: LedgerRows([], read_available=True)
    )
    condition = client.get("/api/plans/jobs/poll-job").json()["condition"]
    assert condition["snapshot_state"] == "unknown"
    assert condition["physical_budget"] == "unknown"
    assert condition["reasons"] == ["snapshot_changed"]


def test_unrecognized_recorded_stage_is_explicit_without_disclosing_its_name(api):
    client, _, factory = api
    add_calls(factory, 1, "private_legacy_stage")
    condition = client.get("/api/plans/jobs/poll-job").json()["condition"]
    assert condition["stage_ownership"] == "unrecognized"
    assert condition["physical_budget"] == "within"
    assert "private_legacy_stage" not in json.dumps(condition)
    assert condition["reasons"] == ["unrecognized_stage"]


def test_legacy_usage_floor_cannot_turn_into_six_remaining_calls(api):
    client, _, factory = api
    with factory() as db:
        row = db.get(PlanGenerationJob, "poll-job")
        row.stage_usage_json = {"legacy": {"calls": 12, "physical_calls": 12}}
        db.commit()
    condition = client.get("/api/plans/jobs/poll-job").json()["condition"]
    assert condition["reserved_calls"] == 0
    assert condition["history_coverage"] == "incomplete"
    assert condition["remaining_calls"] is None
    assert condition["physical_budget"] == "unknown"
    assert condition["reasons"] == ["history_incomplete"]


def test_local_preflight_reservation_still_counts_against_durable_dispatch_limit(api):
    client, _, factory = api
    add_calls(factory, 1)
    with factory() as db:
        db.query(PlanGenerationCall).filter_by(job_id="poll-job").one().outcome = "context_overflow"
        db.commit()
    body = client.get("/api/plans/jobs/poll-job").json()
    assert body["condition"]["reserved_calls"] == 1
    assert body["condition"]["remaining_calls"] == 2
    assert body["condition"]["recorded_pending_calls"] == 0
    assert body["stage_usage"]["assess_patient_context"]["physical_calls"] == 0


from app.features.plan_generation.application.dispatch_budget import PRESENTATION_STAGE_CAPS as _CAPS  # noqa: E402


@pytest.mark.parametrize("clinical,translation,verification,gap,expected", [
    (3, 1, 1, False, "within"),
    (4, 1, 1, False, "exceeded"),
    (3, 1, 1, True, "within"),
    # Chunked presentation: up to PRESENTATION_STAGE_CAPS per stage, then exceeded.
    (1, _CAPS["translate_plan_presentations"], _CAPS["verify_plan_presentations"], False, "within"),
    (1, _CAPS["translate_plan_presentations"] + 1, 0, False, "exceeded"),
    (1, 3, _CAPS["verify_plan_presentations"] + 1, False, "exceeded"),
])
def test_poll_retained_history_preserves_purpose_restricted_presentation_capacity(api, clinical, translation, verification, gap, expected):
    client, _, factory = api
    add_calls(factory, clinical)
    add_calls(factory, translation, "translate_plan_presentations")
    add_calls(factory, verification, "verify_plan_presentations")
    if gap:
        add_calls(factory, 1, "author_gap_continuation")
    response = client.get("/api/plans/jobs/poll-job")
    assert response.status_code == 200, response.text
    condition = response.json()["condition"]
    assert condition["physical_budget"] == expected
    assert condition["reserved_calls"] == clinical + translation + verification + int(gap)
    from app.features.plan_generation.application.dispatch_budget import PRESENTATION_STAGE_CAPS
    assert condition["physical_call_limit"] == 3 + int(gap) + min(translation, PRESENTATION_STAGE_CAPS["translate_plan_presentations"]) + min(verification, PRESENTATION_STAGE_CAPS["verify_plan_presentations"])
