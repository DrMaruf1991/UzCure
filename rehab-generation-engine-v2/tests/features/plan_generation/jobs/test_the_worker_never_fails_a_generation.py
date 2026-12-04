"""NEVER-FAIL (owner 2026-10-04) in the worker: the paths the never-fail wave left.

Inventory rows d28, d29, d30, d31, e5, e6, e7, e10, e12 and the d34 hand-off
(documents admission left out). Driven through the real worker, SqlJobRepo,
the write-ahead call ledger and the wait mechanics over SQLite; only the
three-call pipeline is scripted (real_worker_harness).

- A cause an operator must repair holds the job `queued`, waiting, with an
  operator alert; nothing is marked failed.
- A request this deployment cannot read (a rotated-out PHI key, a build that
  cannot parse it) is held the same way, never failed (d29).
- A paid plan whose patient left the clinic is kept, unlinked, with Doctor
  Attention (d30).
- A document whose text is missing from the snapshot is left out, never the
  generation; the plan names it (d31, d34).
"""

from __future__ import annotations

import logging

import pytest

from app.features.plan_generation.jobs import worker
from app.features.plan_generation.jobs.ai_service_wait import WAIT_STEP
from tests.features.plan_generation.jobs.real_worker_harness import (  # noqa: F401
    PAYLOAD,
    RecordedLeaf,
    good_outcome,
    job_row,
    patch_pipeline,
    real_db as _real_db,
    seed_job,
)

real_db = _real_db

ALERT = "plan_generation_operator_alert code=GENERATION_HELD_FOR_OPERATOR"


def _capture_pipeline(monkeypatch, captured: dict, outcome=None, raises=None):
    """Patch the pipeline and record the keyword arguments the worker passed."""
    from app.features.plan_generation.application import candidate_runner

    patch_pipeline(monkeypatch, RecordedLeaf(), lambda **_: None)

    async def _pipeline(**kw):
        captured.update(kw)
        if raises is not None:
            raise raises
        return outcome if outcome is not None else good_outcome()

    monkeypatch.setattr(candidate_runner, "run_candidate_generation", _pipeline)


def _alerts(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if ALERT in r.getMessage()]


def _operator_alerts(caplog) -> list[str]:
    """Every operator alert line, whatever its code."""
    return [r.getMessage() for r in caplog.records
            if r.getMessage().startswith("plan_generation_operator_alert ")]


def _assert_waiting(factory, job_id: str) -> None:
    row = job_row(factory, job_id)
    assert row.status == "queued", (row.status, row.error_code)
    assert row.progress_step == WAIT_STEP
    assert row.error_code is None and row.completed_at is None


# -- d34 / d31: a document left out is named, never fatal -----------------------


async def test_admissions_documents_not_attached_reach_the_plan(real_db, monkeypatch):
    seed_job(real_db.factory, "docs")
    captured: dict = {}
    _capture_pipeline(monkeypatch, captured)
    await worker._run_job(job_id="docs", payload={**PAYLOAD, "documents_not_attached": [7, 9]})
    assert job_row(real_db.factory, "docs").status == "succeeded"
    assert tuple(captured.get("documents_not_attached") or ()) == (7, 9)


async def test_a_document_missing_from_the_snapshot_is_left_out_not_fatal(real_db, monkeypatch):
    seed_job(real_db.factory, "snap")
    captured: dict = {}
    _capture_pipeline(monkeypatch, captured)
    # An older job: the attachment id is on the request, its text is not in a
    # snapshot (there is none). ClinicalDocumentUnavailable failed it.
    await worker._run_job(job_id="snap", payload={**PAYLOAD, "document_ids": [5]})
    row = job_row(real_db.factory, "snap")
    assert row.status == "succeeded", (row.status, row.error_code)
    assert 5 in tuple(captured.get("documents_not_attached") or ())
    assert "document:5" not in captured["source_texts"]


def test_the_pipeline_names_every_document_not_attached():
    """The pipeline turns the ids into the Doctor Attention finding the plan carries."""
    import inspect

    from app.features.plan_generation.application import candidate_pipeline

    source = inspect.getsource(candidate_pipeline.CandidatePipeline.run)
    assert "clinical_document_not_attached" in source


# -- d29: a request this deployment cannot read is held, never failed -----------


async def test_an_unreadable_payload_is_held_for_the_operator_not_failed(
    real_db, monkeypatch, caplog
):
    seed_job(real_db.factory, "bad")
    captured: dict = {}
    _capture_pipeline(monkeypatch, captured)
    caplog.set_level(logging.ERROR)
    await worker._run_job(job_id="bad", payload={"doctor_id": "not-a-number"})
    _assert_waiting(real_db.factory, "bad")
    row = job_row(real_db.factory, "bad")
    assert (row.attempt_count or 0) == 0 and row.worker_id is None
    assert captured == {}, "nothing is judged or bought"
    alerts = _alerts(caplog)
    assert any("cause=JOB_PAYLOAD_UNREADABLE" in a and "job_id=bad" in a and "wait=1" in a for a in alerts)
    assert all("not-a-number" not in r.getMessage() for r in caplog.records)


async def test_a_request_under_a_rotated_out_key_waits_and_runs_when_the_key_returns(
    real_db, monkeypatch, caplog
):
    """The real cause behind an undecryptable request: the PHI key ring no
    longer holds the key the row was written under. Failing the job lost the
    doctor's case for good; held, it runs as soon as the operator restores the
    key - with every wait alerted, and nothing bought while it waits."""
    from cryptography.fernet import Fernet

    from app.core import encryption

    seed_job(real_db.factory, "rotated")  # written under the process's key
    written_under = encryption.get_encryptor()
    captured: dict = {}
    _capture_pipeline(monkeypatch, captured)
    caplog.set_level(logging.ERROR)

    def state():
        # Plain columns only: this test's own read must not decrypt the row.
        from app.models.plan_generation_job import PlanGenerationJob as J

        with real_db.factory() as s:
            return s.query(J.status, J.progress_step, J.error_code, J.worker_id).filter(J.id == "rotated").one()

    monkeypatch.setattr(encryption, "_encryptor", encryption.FieldEncryption(Fernet.generate_key().decode()))
    for wait in (1, 2):
        caplog.clear()
        # Due again: the dispatcher hands the row out after its backoff.
        await worker._run_job(job_id="rotated")
        assert tuple(state()) == ("queued", WAIT_STEP, None, None)
        assert captured == {}
        assert any(
            "cause=JOB_PAYLOAD_UNREADABLE" in a and f"wait={wait}" in a for a in _alerts(caplog)
        ), _alerts(caplog)

    monkeypatch.setattr(encryption, "_encryptor", written_under)  # the operator's repair
    await worker._run_job(job_id="rotated")
    row = job_row(real_db.factory, "rotated")
    assert row.status == "succeeded", (row.status, row.error_code)
    assert captured, "the doctor's own case ran"


# -- e10: a newer build's request stays unclaimed, waiting ----------------------


async def test_a_newer_builds_request_waits_unclaimed_with_an_alert(real_db, monkeypatch, caplog):
    seed_job(real_db.factory, "newer")
    captured: dict = {}
    _capture_pipeline(monkeypatch, captured)
    caplog.set_level(logging.ERROR)
    await worker._run_job(job_id="newer", payload={**PAYLOAD, "added_by_a_newer_build": "v"})
    _assert_waiting(real_db.factory, "newer")
    row = job_row(real_db.factory, "newer")
    assert (row.attempt_count or 0) == 0 and row.worker_id is None
    assert captured == {}
    assert any("cause=JOB_VERSION_UNSUPPORTED" in line for line in _alerts(caplog))


# -- d28: an unexpected error waits; the operator is alerted from the 6th wait --


async def test_an_unexpected_error_waits_and_alerts_from_the_sixth_wait(
    real_db, monkeypatch, caplog
):
    seed_job(real_db.factory, "boom")
    _capture_pipeline(monkeypatch, {}, raises=RuntimeError("defect"))
    caplog.set_level(logging.ERROR)
    for attempt in range(1, 7):
        caplog.clear()
        await worker._run_job(job_id="boom", payload=dict(PAYLOAD))
        _assert_waiting(real_db.factory, "boom")
        alerts = _alerts(caplog)
        if attempt < 6:
            assert alerts == [], (attempt, alerts)
        else:
            assert len(alerts) == 1 and "cause=UNEXPECTED_ERROR" in alerts[0] and "wait=6" in alerts[0]


# -- e12: settings that do not load wait, never fail ----------------------------


async def test_settings_that_do_not_load_wait_instead_of_failing(real_db, monkeypatch):
    seed_job(real_db.factory, "cfg")
    _capture_pipeline(monkeypatch, {})

    def broken():
        raise ValueError("PLAN_V2_GENERATION_DEADLINE_SECONDS out of range")

    monkeypatch.setattr(worker, "get_plan_v2_settings", broken)
    await worker._run_job(job_id="cfg", payload=dict(PAYLOAD))
    _assert_waiting(real_db.factory, "cfg")


# -- e5, e6, e7: provider configuration holds with an alert at once -------------


class _ProviderRefusal(Exception):
    def __init__(self, status: int):
        super().__init__(f"provider said {status}")
        self.status_code = status


@pytest.mark.parametrize(
    "status, cause", [(401, "PROVIDER_AUTH_FAILURE"), (404, "PROVIDER_REQUEST_INVALID")]
)
async def test_a_provider_configuration_refusal_holds_with_an_alert(
    real_db, monkeypatch, caplog, status, cause
):
    seed_job(real_db.factory, "prov")
    _capture_pipeline(monkeypatch, {}, raises=_ProviderRefusal(status))
    caplog.set_level(logging.ERROR)
    await worker._run_job(job_id="prov", payload=dict(PAYLOAD))
    # OWNER CONTRACT (2026-10-10) supersedes e5/e6: a refused key or an invalid
    # model is not healed by waiting. The job stops at once with its own code
    # and an immediate operator alert naming what to fix.
    from app.features.plan_generation.jobs.ai_service_wait import stop_alert_code

    row = job_row(real_db.factory, "prov")
    assert (row.status, row.error_code) == ("failed", cause) and row.failure_class
    assert any(f"code={stop_alert_code(cause)}" in line and f"cause={cause}" in line
               for line in _operator_alerts(caplog))


async def test_no_configured_provider_holds_with_an_alert(real_db, monkeypatch, caplog):
    from app.features.plan_generation.domain.errors import LLMUpstreamError

    seed_job(real_db.factory, "none")
    _capture_pipeline(monkeypatch, {})

    def no_provider():
        raise LLMUpstreamError("No enabled configured generation provider is available.")

    monkeypatch.setattr(worker, "build_llm_provider", no_provider)
    caplog.set_level(logging.ERROR)
    await worker._run_job(job_id="none", payload=dict(PAYLOAD))
    # OWNER CONTRACT (2026-10-10) supersedes e7: stopped at once, alerted.
    row = job_row(real_db.factory, "none")
    assert (row.status, row.error_code) == ("failed", "PROVIDER_NOT_CONFIGURED") and row.failure_class
    assert any("code=PROVIDER_NOT_CONFIGURED" in line for line in _operator_alerts(caplog))


# -- d30: the paid plan is kept, unlinked, with Doctor Attention ----------------


async def test_a_paid_plan_whose_patient_left_is_kept_unlinked(real_db, monkeypatch):
    from app.features.plan_generation.domain.errors import PatientNotFound
    from app.features.plan_generation.infrastructure import patient_identity

    seed_job(real_db.factory, "gone", patient_id=99)
    _capture_pipeline(monkeypatch, {})

    def gone(db, plan, *, patient_id, clinic_id):
        raise PatientNotFound("The generation patient is no longer available in this clinic.")

    monkeypatch.setattr(patient_identity, "bind_plan_patient_identity", gone)
    ledgered: list = []
    monkeypatch.setattr(
        worker, "build_ledger_entry", lambda *, cmd, outcome, review=None: ledgered.append(cmd.patient_id)
    )
    await worker._run_job(job_id="gone", payload={**PAYLOAD, "patient_id": 99})
    row = job_row(real_db.factory, "gone")
    assert row.status == "succeeded", (row.status, row.error_code)
    result = row.result_json
    assert (result.get("plan_metadata") or {}).get("patient_id") in ("", None)
    assert (result.get("plan_metadata") or {}).get("patient_name") in ("", None)
    finding = next(f for f in result.get("findings") or [] if f.get("code") == "PLAN_PATIENT_UNAVAILABLE")
    assert finding["message_key"] == "finding.PLAN_PATIENT_UNAVAILABLE"
    assert finding["detail"].startswith("The patient this plan was prepared for")
    assert any(
        isinstance(r, dict) and r.get("code") == "plan_patient_unavailable"
        for r in result.get("escalation_reasons") or []
    )
    assert result.get("escalation_level") == "escalated"
    assert ledgered in ([], [None]), "an unlinked plan is never ledgered against the patient"


def test_the_unlinked_plan_finding_is_written_in_every_plan_language():
    from app.features.plan_generation.application.review_localization import review_detail

    texts = [review_detail("PLAN_PATIENT_UNAVAILABLE", lang) for lang in ("en", "ru", "uz", "uz-cyrl")]
    assert all(texts) and len(set(texts)) == 4


class _QuotaRefusal(_ProviderRefusal):
    def __init__(self):
        super().__init__(429)
        self.body = {"error": {"type": "insufficient_quota", "code": "insufficient_quota",
                               "message": "You exceeded your current quota, please check your plan and billing details."}}


async def test_an_unfunded_provider_account_stops_at_once_as_a_quota_failure(real_db, monkeypatch, caplog):
    """Staging job 61560468 (2026-10-10): insufficient_quota is a billing stop -
    never PROVIDER_AUTH_FAILURE, never a timeout, never a wait, never an empty
    `succeeded` draft. The operator gets PROVIDER_CREDIT_EXHAUSTED at once."""
    seed_job(real_db.factory, "quota")
    _capture_pipeline(monkeypatch, {}, raises=_QuotaRefusal())
    caplog.set_level(logging.ERROR)
    await worker._run_job(job_id="quota", payload=dict(PAYLOAD))
    row = job_row(real_db.factory, "quota")
    assert (row.status, row.error_code, row.failure_class) == ("failed", "PROVIDER_QUOTA_EXHAUSTED", "transient")
    assert row.result_json is None
    assert any("code=PROVIDER_CREDIT_EXHAUSTED" in line for line in _operator_alerts(caplog))
