"""SILENT-5: a generation never leaves the server without the patient's record names.

Root (worker.py, before the fix): reading the names the record knows for the
patient (and the people around them) for de-identification was wrapped in
`except Exception: logger.warning(...); known_identifiers = ()`. A database
blip or a defect in that read let the generation proceed with the label and
pattern passes only, so an unlabelled patient or caregiver name in the
narrative was dispatched to the external model, with a warning line as the
only trace: no wait, no operator alert, nothing on the job.

Now the read is retried through a database outage, and a read that still fails
stops the attempt BEFORE any dispatch: the job waits queued and resumes
(NEVER-FAIL: transient -> visible wait), the operator is alerted from the
existing wait threshold, and nothing is sent.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.jobs import worker
from tests.features.plan_generation.jobs.real_worker_harness import (  # noqa: F401
    PAYLOAD,
    RecordedLeaf,
    job_row,
    patch_pipeline,
    real_db,
    seed_job,
)
from tests.features.plan_generation.jobs.test_the_worker_never_fails_a_generation import (
    _assert_waiting,
    _capture_pipeline,
)


@pytest.mark.parametrize("failure", ["defect", "outage"])
async def test_an_unreadable_record_name_stops_before_any_dispatch_and_waits(real_db, monkeypatch, failure):
    from sqlalchemy.exc import TimeoutError as PoolTimeout

    from app.core import db_retry

    monkeypatch.setattr(db_retry, "_OUTAGE_DELAYS_S", (0.0,))
    seed_job(real_db.factory, f"names-{failure}")
    captured: dict = {}
    _capture_pipeline(monkeypatch, captured)
    reads: list[int] = []

    def unreadable(db, patient_id, clinic_id):
        reads.append(1)
        raise PoolTimeout("QueuePool limit reached") if failure == "outage" else RuntimeError("defect")

    monkeypatch.setattr(worker, "_patient_known_identifiers", unreadable)
    await worker._run_job(job_id=f"names-{failure}", payload=dict(PAYLOAD))
    assert captured == {}, "nothing was dispatched without the record's names"
    _assert_waiting(real_db.factory, f"names-{failure}")
    if failure == "outage":
        assert len(reads) == 2, "an outage is retried before the attempt waits"


async def test_readable_names_reach_source_preparation(real_db, monkeypatch):
    seed_job(real_db.factory, "names-ok")
    captured: dict = {}
    _capture_pipeline(monkeypatch, captured)
    monkeypatch.setattr(worker, "_patient_known_identifiers", lambda db, p, c: ("Rustam Aliev",))
    await worker._run_job(job_id="names-ok", payload=dict(PAYLOAD))
    assert job_row(real_db.factory, "names-ok").status == "succeeded"
    assert tuple(captured.get("known_identifiers") or ()) == ("Rustam Aliev",)
