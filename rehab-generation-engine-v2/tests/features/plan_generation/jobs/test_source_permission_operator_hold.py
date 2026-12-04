"""Missing source authority holds the real job with an actionable operator reason."""
import logging
from app.features.plan_generation.jobs import worker
from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError
from tests.features.plan_generation.jobs.real_worker_harness import PAYLOAD, seed_job, job_row, real_db as _real_db
from tests.features.plan_generation.jobs.test_the_worker_never_fails_a_generation import _capture_pipeline, _alerts, _operator_alerts

real_db = _real_db

async def test_source_permission_denial_is_a_precise_immediate_operator_hold(real_db, monkeypatch, caplog):
    seed_job(real_db.factory, "source-denied")
    captured = {}
    _capture_pipeline(monkeypatch, captured, raises=PermissionAuthorityError("synthetic protected review detail"))
    caplog.set_level(logging.ERROR)
    await worker._run_job(job_id="source-denied", payload=dict(PAYLOAD))
    assert captured, "The denial must reach the actual generation handler"
    # OWNER CONTRACT (2026-10-10): a job-level authority refusal is never
    # held (staging bbc6df55 waited four times, ~105 s): it stops at once with
    # its own code and an immediate operator alert naming what to fix.
    assert any("code=SOURCE_PERMISSION_REQUIRED" in line and "cause=SOURCE_PERMISSION_REQUIRED" in line
               for line in _operator_alerts(caplog))
    row = job_row(real_db.factory, "source-denied")
    assert (row.status, row.error_code, row.failure_class) == ("failed", "SOURCE_PERMISSION_REQUIRED", "transient")
    assert row.result_json is None and row.completed_at is not None
