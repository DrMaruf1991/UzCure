"""Cancelling must stop the WORK, not merely fence the write.

`job_repo.cancel` flipped the row to `cancelled` and told the running generation
nothing. The worker carried on to completion at frontier rates; only its
terminal write was fenced out by the worker-id guard. The doctor pressed cancel,
the screen said cancelled, and the tokens kept burning to the end — on the most
expensive route the router can select.

The mechanism to stop it plainly existed: `main.py` cancels every inflight task
at shutdown. It was simply never wired to the cancel endpoint.

One mechanism is not enough. gunicorn runs WEB_CONCURRENCY workers, each with
its own dispatcher, so the DELETE may land in a different process from the one
generating. So there are two:
  * in-process, immediate — `cancel_inflight_job(job_id)`;
  * cross-process, at the next stage boundary — `report()` refuses to advance a
    row that is no longer `running`.
"""

from __future__ import annotations

import pathlib
import re

_BE = pathlib.Path(__file__).resolve().parents[2] / "app"


def test_update_progress_reports_whether_the_row_is_still_running():
    src = (_BE / "features/plan_generation/infrastructure/job_repo.py").read_text(encoding="utf-8")
    block = re.search(r"async def update_progress\((.*?)\n    async def ", src, re.S)
    assert block, "update_progress not found"
    body = block.group(1)
    assert 'PlanGenerationJob.status == "running"' in body, (
        "the progress write must be guarded on the row still being running, or "
        "nothing can tell a cancelled generation to stop"
    )
    assert "-> bool" in body.splitlines()[0] or "-> bool" in block.group(1)[:120]


def test_the_worker_stops_at_a_stage_boundary_when_the_row_is_not_running():
    src = (_BE / "features/plan_generation/jobs/worker.py").read_text(encoding="utf-8")
    assert "still_running is False" in src, (
        "the worker must stop on an explicit False; a truthiness check would "
        "also kill a healthy generation whenever the value is merely ambiguous"
    )
    assert "asyncio.CancelledError" in src


def test_a_specific_job_can_be_cancelled_in_process():
    src = (_BE / "features/plan_generation/jobs/worker.py").read_text(encoding="utf-8")
    assert "_TASK_BY_JOB" in src, "tasks must be keyed by job id, not only pooled"
    assert "def cancel_inflight_job(" in src


def test_the_cancel_endpoint_actually_calls_it():
    src = (_BE / "features/plan_generation/api/routes.py").read_text(encoding="utf-8")
    assert "cancel_inflight_job(job_id)" in src, (
        "flipping the row without stopping the task is what let a cancelled "
        "generation run to completion at frontier rates"
    )
