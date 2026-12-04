"""A patient-context snapshot that does not verify STOPS the job (ROOT W-5, 2026-10-11).

REWRITTEN. This file pinned NEVER-FAIL d32 (b9d509f): a snapshot naming other owners, with
a mismatched fingerprint or an invalid source mapping was "left out" and the plan was
generated from the submitted case with a PATIENT_CONTEXT_NOT_VERIFIED finding. The Fable
reconciliation (outputs/CONSOLIDATED-PRIOR-FINDINGS-LEDGER-2026-10-11.md section 7, W-5)
classified that as a security gate converted into a doctor task: a tenancy violation is a
cross-owner record set, and no paid generation may proceed around it. The invariant now:
the job ends `failed` with TENANCY_VIOLATION (failure_class data), the pipeline never runs
(zero provider requests), no text of the refused snapshot is read, and the operator is
alerted with the reason code. A snapshot that verifies is generated from as before.

Driven through the real worker over SQLite (real_worker_harness); only the
three-call pipeline is scripted.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from app.features.plan_generation.jobs import worker
from app.features.plan_generation.infrastructure.patient_context_snapshot import (
    SNAPSHOT_SCHEMA,
    source_fingerprint,
)
from tests.features.plan_generation.jobs.real_worker_harness import (  # noqa: F401
    PAYLOAD,
    RecordedLeaf,
    good_outcome,
    job_row,
    patch_pipeline,
    real_db,
    seed_job,
)

SECRET = "RECORD-TEXT-FROM-ANOTHER-OWNER"


def _source(source_id: str, kind: str = "patient_profile") -> dict:
    return {
        "source_id": source_id,
        "kind": kind,
        "temporal_status": "current",
        "recorded_at": None,
        "text": f"Record: {kind}\n{SECRET} {source_id}",
    }


def _snapshot(*, subject: dict, sources: list[dict], fingerprint: str | None = None) -> dict:
    return {
        "schema_version": SNAPSHOT_SCHEMA,
        "subject": subject,
        "captured_at": "2026-10-01T00:00:00+00:00",
        "sources": sources,
        "content_sha256": fingerprint if fingerprint is not None else source_fingerprint(sources),
    }


OWN = {"patient_id": 7, "clinic_id": PAYLOAD["clinic_id"], "doctor_id": PAYLOAD["doctor_id"]}
SOURCES = [_source("patient360:profile"), _source("document:5", "clinical_document")]

CASES = {
    "subject_mismatch": _snapshot(subject={**OWN, "patient_id": 8}, sources=SOURCES),
    "fingerprint_mismatch": _snapshot(subject=OWN, sources=SOURCES, fingerprint="0" * 64),
    "source_mapping_invalid": _snapshot(subject=OWN, sources=[_source("elsewhere:1")]),
}


def _capture(monkeypatch, captured: dict) -> None:
    from app.features.plan_generation.application import candidate_runner
    from app.features.plan_generation.infrastructure import patient_identity

    patch_pipeline(monkeypatch, RecordedLeaf(), lambda **_: None)
    # The patients table is not part of this harness; identity binding is
    # covered by its own tests (d30). The ledger write needs it as well.
    monkeypatch.setattr(patient_identity, "bind_plan_patient_identity", lambda *a, **k: None)
    from app.features.plan_generation.infrastructure import job_repo

    # The audit row is built (and would be inserted in the success transaction);
    # this SQLite harness has no evidence_ledger table, so the insert is a no-op.
    monkeypatch.setattr(
        worker, "build_ledger_entry", lambda *, cmd, outcome, review=None: SimpleNamespace(plan_id="ledger-1")
    )
    monkeypatch.setattr(job_repo, "_insert_audit_row", lambda db, entry, job_id: None)

    async def _pipeline(**kw):
        captured.update(kw)
        return good_outcome()

    monkeypatch.setattr(candidate_runner, "run_candidate_generation", _pipeline)


@pytest.mark.parametrize("reason", sorted(CASES))
async def test_an_unverifiable_snapshot_stops_the_job_before_any_provider_request(
    real_db, monkeypatch, caplog, reason
):
    seed_job(real_db.factory, reason, patient_id=OWN["patient_id"])
    captured: dict = {}
    _capture(monkeypatch, captured)
    caplog.set_level(logging.ERROR)
    payload = {
        **PAYLOAD,
        "patient_id": OWN["patient_id"],
        "document_ids": [5],
        "patient_context_snapshot": CASES[reason],
    }
    await worker._run_job(job_id=reason, payload=payload)

    row = job_row(real_db.factory, reason)
    assert (row.status, row.error_code, row.failure_class) == ("failed", "TENANCY_VIOLATION", "data"), (
        row.status, row.error_code, row.failure_class)
    assert row.result_json is None and row.outcome is None
    # Never generated: the pipeline (every provider request) did not run.
    assert captured == {}, "the pipeline must not run around a tenancy violation"
    # The operator is told, with the reason code (codes and ids only).
    alerts = [r.getMessage() for r in caplog.records if "operator_alert code=TENANCY_VIOLATION" in r.getMessage()]
    assert alerts and all(f"reason={reason}" in line for line in alerts), alerts
    assert all(SECRET not in r.getMessage() for r in caplog.records)


async def test_a_verified_snapshot_is_still_generated_from(real_db, monkeypatch):
    """The guard is unchanged for a snapshot that verifies: its sources are read."""
    seed_job(real_db.factory, "ok", patient_id=OWN["patient_id"])
    captured: dict = {}
    _capture(monkeypatch, captured)
    payload = {
        **PAYLOAD,
        "patient_id": OWN["patient_id"],
        "document_ids": [5],
        "patient_context_snapshot": _snapshot(subject=OWN, sources=SOURCES),
    }
    await worker._run_job(job_id="ok", payload=payload)
    assert job_row(real_db.factory, "ok").status == "succeeded"
    assert {"patient360:profile", "document:5"} <= set(captured["source_ids"])
    assert not captured.get("documents_not_attached")


def test_a_stored_withheld_context_finding_still_renders_in_every_plan_language():
    """Plans stored before W-5 carry the finding; history keeps rendering."""
    from app.features.plan_generation.application.review_localization import review_detail

    texts = [review_detail("PATIENT_CONTEXT_NOT_VERIFIED", lang) for lang in ("en", "ru", "uz", "uz-cyrl")]
    assert all(texts) and len(set(texts)) == 4, texts


def test_the_generation_path_has_no_withheld_context_branch():
    """The funnel is gone from every layer: no flag, no finding emitted at generation."""
    import inspect

    from app.features.plan_generation.application import candidate_pipeline, candidate_runner

    assert "patient_context_withheld" not in inspect.signature(candidate_runner.run_candidate_generation).parameters
    assert "patient_context_not_verified" not in inspect.getsource(candidate_pipeline.CandidatePipeline.run)
    assert "_without_unverifiable_snapshot" not in inspect.getsource(worker)
