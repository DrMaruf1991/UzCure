"""A stage-entry notification does not prove a completed clinical layer."""

import pytest

from app.features.plan_generation.domain.errors import LLMPostprocessingError
from app.features.plan_generation.jobs import worker
from tests.unit import test_worker_reliability_fixes as harness
from tests.fixture_schema import create_tables

db = harness.db


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "steps",
    [
        ["assess_patient_context"],
        [
            "assess_patient_context",
            "author_grounded_rehabilitation_plan",
            "author_grounded_rehabilitation_plan",
        ],
    ],
)
async def test_failed_worker_never_calls_stage_entry_completed(db, monkeypatch, steps):
    from app.db.database import engine
    from app.models.llm_usage_log import LLMUsageLog

    create_tables(engine, [LLMUsageLog.__table__])
    monkeypatch.setattr(
        worker, "resolve_timeout_budget", lambda: ("offline-fixture", (120, 120, 120), "fixture")
    )
    job_id = harness._seed(db, "wrf-partial-truth", attempt_count=0)

    async def execute(cmd, *, job_id, report_progress=None):
        for step in steps:
            await report_progress(step)
        raise LLMPostprocessingError("Controlled local processing failure")

    harness._stub_generation(monkeypatch, execute)
    await worker._run_job_inner(job_id=job_id, payload=harness._payload())
    row = harness._row(db, job_id)
    assert row.status == "failed" and row.error_code == "LLM_POSTPROCESSING_ERROR"
    partial = row.failure_trace_json["self_report"]
    assert partial["reached_stage"] == steps[-1]
    assert partial["stages_completed"] == []
    assert partial["stages_started"] == steps
    assert partial["completion_evidence"] == "not_available_in_partial_report"
    assert set(partial["stage_timings_ms"]) == set(steps)
    assert all(value >= 0 for value in partial["stage_timings_ms"].values())
    assert partial["attempt_count"] == 1
    assert row.plan_id is None


def test_partial_stage_times_accumulate_repeat_entries_without_inventing_completion():
    observed = worker._partial_stage_observations(
        [("first", 1.0), ("second", 2.0), ("second", 2.25)], 3.0
    )
    assert observed == {
        "reached_stage": "second",
        "stages_started": ["first", "second", "second"],
        "stage_timings_ms": {"first": 1000, "second": 1000},
    }
    assert worker._partial_stage_observations([], 3.0) == {
        "reached_stage": "",
        "stages_started": [],
        "stage_timings_ms": {},
    }
