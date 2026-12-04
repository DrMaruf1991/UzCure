import json
from types import SimpleNamespace

import pytest

from app.features.plan_generation.api import routes
from app.features.plan_generation.application.ports import JobRecord


async def read_status(monkeypatch, stage_usage, status="failed"):
    record = JobRecord(
        job_id="cost-summary",
        status=status,
        progress_step="failed",
        result=None,
        error_code=None,
        error_message=None,
        created_at="2026-09-06T00:00:00Z",
        started_at=None,
        completed_at="2026-09-06T00:01:00Z",
        stage_usage=stage_usage,
    )

    class Repository:
        def __init__(self, db):
            pass

        async def get(self, **scope):
            assert scope == {"job_id": "cost-summary", "doctor_id": 9, "clinic_id": 4}
            return record

        async def poll_fingerprint(self, **scope):
            return (record.status, record.progress_step, None, 0)

    monkeypatch.setattr(routes, "SqlJobRepo", Repository)
    # This unit supplies a repository double and no database. The actual
    # DB-backed poll suite covers clinical-stage reads; no timing is known here.
    monkeypatch.setattr(
        "app.features.plan_generation.infrastructure.clinical_stages._projection_events",
        lambda db, job_id: [],
    )
    monkeypatch.setattr(
        "app.features.plan_generation.infrastructure.clinical_stages.clinical_stages",
        lambda db, job_id, *, events=None: [],
    )
    response = await routes.get_plan_job(
        job_id="cost-summary",
        if_none_match=None,
        db=None,
        current_user=SimpleNamespace(id=9),
        clinic_id=4,
    )
    return json.loads(response.body)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["failed", "succeeded", "needs_clinician_input", "cancelled"])
async def test_public_job_summary_preserves_unknown_cost(monkeypatch, status):
    body = await read_status(
        monkeypatch,
        {
            "understanding": {
                "cost_is_partial": True,
                "unknown_usage_calls": 2,
                "estimated_cost_usd": 0.0,
            },
            "construction": {
                "cost_is_partial": False,
                "unknown_usage_calls": 0,
                "estimated_cost_usd": 0.23,
            },
        },
        status,
    )
    assert body.get("cost_is_partial") is True
    assert body.get("unknown_usage_calls") == 2
    assert body["stage_usage"]["understanding"]["cost_is_partial"] is True


@pytest.mark.asyncio
async def test_priced_calls_with_unknown_tokens_are_not_mislabeled_as_unknown_cost(monkeypatch):
    body = await read_status(
        monkeypatch,
        {
            "verification": {"cost_is_partial": False, "unknown_usage_calls": 1},
        },
    )
    assert body["cost_is_partial"] is False
    assert body["unknown_usage_calls"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("stages", [None, {}, {"legacy": {"calls": 1, "estimated_cost_usd": 0.0}}])
async def test_missing_legacy_accounting_is_unknown_not_free(monkeypatch, stages):
    body = await read_status(monkeypatch, stages)
    assert body["cost_is_partial"] is None
    assert body["unknown_usage_calls"] is None


@pytest.mark.asyncio
async def test_a_known_partial_stage_survives_an_unknown_legacy_stage(monkeypatch):
    body = await read_status(
        monkeypatch,
        {
            "legacy": {"calls": 1},
            "verification": {"cost_is_partial": True, "unknown_usage_calls": 1},
        },
    )
    assert body["cost_is_partial"] is True
    assert body["unknown_usage_calls"] is None  # exact total cannot be established
