"""§8.3: the artifact the pipeline signed is persisted once, server-owned, never
returned by a doctor-facing read, and an approval refuses one that no longer
matches its signature."""
from __future__ import annotations

import asyncio
import json
import logging
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.candidate_pipeline import artifact_signature
from app.features.plan_generation.infrastructure.plan_writer import verified_pipeline_signature

# Written only inside the artifact: finding it in a response or a stored plan
# row means the artifact itself got there.
_MARKER = "artifact-only phase name"
_OPERATOR_TELEMETRY = ("model", "provider", "input_tokens", "estimated_cost_usd")


def _signed(plan):
    artifact = {"plan": plan, "subject": {"patient_id": 1, "clinic_id": 1}, "approval_state": "AWAITING_DOCTOR_REVIEW"}
    artifact["artifact_signature"] = artifact_signature(artifact)
    return artifact


def _artifact():
    return _signed({"phases": [{"phase_number": 1, "phase_name": _MARKER}]})


def _result(artifact=None):
    """A stored three-layer job result, as `_outcome_to_result` writes it."""
    meta = {
        "safety": {
            "pipeline": "three-layer",
            "artifact_signature": "a" * 64,
            "policy_version": "policy/1",
            "policy_hash": "b" * 64,
            "media_bindings": [],
        },
        "model": "gpt-test",
        "provider": "openai",
        "input_tokens": 1200,
        "estimated_cost_usd": 0.42,
    }
    if artifact is not None:
        meta["artifact"] = artifact
    return {
        "verdict": "proceed",
        "plan_metadata": {},
        "phases": [{"phase_number": 1, "phase_name": "early", "exercises": []}],
        "__meta": meta,
    }


# ── the doctor-facing reads ──────────────────────────────────────────────────


def test_the_artifact_is_never_sent_to_a_polling_screen(monkeypatch):
    """Through GET /jobs/{id}, the route the review screen polls."""
    from app.features.plan_generation.api import routes
    from app.features.plan_generation.application.ports import JobRecord

    record = JobRecord(
        job_id="job-1", status="succeeded", progress_step="assess_patient_context",
        result=_result(_artifact()), error_code=None, error_message=None,
        created_at="2026-09-13T10:00:00Z", started_at=None, completed_at="2026-09-13T10:05:00Z",
    )

    class Repository:
        def __init__(self, db):
            pass

        async def get(self, **scope):
            return record

        async def poll_fingerprint(self, **scope):
            return (record.status, record.progress_step, None, 0)

    monkeypatch.setattr(routes, "SqlJobRepo", Repository)
    # This projection fixture has no database or clinical-stage event rows.
    # Actual database-backed polling and its query budget are tested separately.
    monkeypatch.setattr(
        "app.features.plan_generation.infrastructure.clinical_stages._projection_events",
        lambda db, job_id: [],
    )
    monkeypatch.setattr(
        "app.features.plan_generation.infrastructure.clinical_stages.clinical_stages",
        lambda db, job_id, *, events=None: [],
    )
    response = asyncio.run(
        routes.get_plan_job(
            job_id="job-1", if_none_match=None, db=None, current_user=SimpleNamespace(id=9), clinic_id=3
        )
    )
    assert _MARKER not in response.body.decode("utf-8")
    meta = json.loads(response.body)["result"]["__meta"]
    assert "artifact" not in meta
    assert not set(_OPERATOR_TELEMETRY) & set(meta), meta
    assert meta["safety"]["pipeline"] == "three-layer"


def test_the_pre_edit_original_never_returns_the_artifact_or_operator_telemetry(monkeypatch):
    """GET /jobs/{id}/original returned `original_result_json` raw. The first
    edit or media answer copies the whole stored result there, artifact and
    cost telemetry included."""
    from app.features.plan_generation.api import routes

    class Repository:
        def __init__(self, db):
            pass

        async def get_original_result(self, **scope):
            return _result(_artifact())

    monkeypatch.setattr(routes, "SqlJobRepo", Repository)
    response = asyncio.run(
        routes.get_original_plan(job_id="job-1", db=None, current_user=SimpleNamespace(id=9), clinic_id=3)
    )
    assert _MARKER not in response.body.decode("utf-8")
    meta = json.loads(response.body)["original_result"]["__meta"]
    assert not set(_OPERATOR_TELEMETRY) & set(meta), meta
    assert meta["safety"]["pipeline"] == "three-layer", "the clinical record stays"


class _Tx:
    """A session double with one transaction: writes stay pending until commit,
    and a rollback discards them, which is what these tests are about."""

    def __init__(self):
        self.pending: list[tuple[str, dict]] = []
        self.committed: list[tuple[str, dict]] = []
        self.rollbacks = 0

    def execute(self, statement, params=None):
        sql = " ".join(str(statement).split())
        self.pending.append((sql, dict(params or {})))
        if sql.startswith("INSERT INTO rehab_plans"):
            rows = [(41,)]
        elif sql.startswith("INSERT INTO rehab_phases"):
            rows = [(51, params["phase_number"])]
        elif "FROM rehab_phases" in sql:
            rows = [(1, "early", 14, None, None, None)]
        else:
            rows = []
        return SimpleNamespace(first=lambda: rows[0] if rows else None, fetchall=lambda: rows)

    def flush(self):
        pass

    def commit(self):
        self.committed, self.pending = self.committed + self.pending, []

    def rollback(self):
        self.rollbacks += 1
        self.pending = []


def _approve(monkeypatch, result, db=None):
    """The real `write_approved_plan`, over the session double."""
    from app.features.plan_generation.infrastructure import plan_writer as pw

    db = db or _Tx()
    writer = pw.SqlPlanWriter(db)
    monkeypatch.setattr(pw, "get_encryptor", lambda: SimpleNamespace(encrypt=lambda text: b"ciphertext"))
    monkeypatch.setattr(pw, "blind_index_field", lambda *args, **kwargs: "hash")
    monkeypatch.setattr(writer, "_resolve_patient_id", lambda **kwargs: 1)
    monkeypatch.setattr(writer, "_resolve_output_language", lambda **kwargs: "en")
    monkeypatch.setattr(writer, "_next_version", lambda *args: 1.0)
    asyncio.run(
        writer.write_approved_plan(
            job_id="job-1", doctor_id=9, clinic_id=3, result_json=result, approved_by_id=9
        )
    )
    return db


def _plan_row_writes(db) -> list[dict]:
    """Every value committed to `rehab_plans.ai_raw_response`, in order."""
    return [
        json.loads(params.get("raw") or params["ai_raw_response"])
        for sql, params in db.committed
        if sql.startswith(("INSERT INTO rehab_plans", "UPDATE rehab_plans"))
    ]


def test_the_plan_detail_never_returns_the_artifact(monkeypatch):
    """GET /plans/{id}/full returns `ai_raw_response` whole, and that column is
    plain JSON. The approval gate reads the job's copy, so the plan row never
    needs the artifact."""
    from app.api.endpoints import plan_save
    from app.models.plan_exercise import PlanExercise
    from app.models.rehab_plan import RehabPlan
    from tests.api.test_doctor_plans import _FakeDB

    writes = _plan_row_writes(_approve(monkeypatch, _result(_artifact())))
    assert writes and not any(_MARKER in json.dumps(raw) for raw in writes)

    db = _FakeDB()
    db.set_result(
        RehabPlan,
        SimpleNamespace(
            id=41, patient_id=1, doctor_id=9, status="approved", diagnosis="d",
            clinical_interpretation=None, ai_raw_response=writes[-1],
        ),
    )
    db.set_result(PlanExercise, [])
    response = plan_save.get_full_plan(
        plan_id=41, current_user=SimpleNamespace(id=9, role="doctor"), db=db, clinic_id=3
    )
    assert _MARKER not in json.dumps(response, default=str)


# ── the approval gate ────────────────────────────────────────────────────────


def test_a_persisted_artifact_that_matches_its_signature_is_accepted():
    artifact = _signed({"phases": [{"phase_number": 1}]})
    assert verified_pipeline_signature({"__meta": {"artifact": artifact}}) == artifact["artifact_signature"]


def test_a_tampered_artifact_is_refused():
    from app.features.plan_generation.domain.errors import SignedArtifactMismatch

    artifact = _signed({"phases": [{"phase_number": 1}]})
    artifact["plan"]["phases"][0]["phase_number"] = 2
    with pytest.raises(SignedArtifactMismatch, match="does not match its signature"):
        verified_pipeline_signature({"__meta": {"artifact": artifact}})


def test_a_result_from_before_persistence_has_no_signature_to_verify():
    assert verified_pipeline_signature({"__meta": {}}) == ""


def test_the_approval_records_the_signature_of_the_persisted_artifact(monkeypatch):
    from app.features.plan_generation.infrastructure.plan_writer import DELIVERY_APPROVAL_KEY

    artifact = _artifact()
    block = _plan_row_writes(_approve(monkeypatch, _result(artifact)))[-1][DELIVERY_APPROVAL_KEY]
    assert block["pipeline_artifact_signature"] == artifact["artifact_signature"] != "a" * 64


def test_a_result_without_an_artifact_records_the_signature_it_echoes(monkeypatch):
    """A job generated before the artifact was persisted keeps the old record."""
    from app.features.plan_generation.infrastructure.plan_writer import DELIVERY_APPROVAL_KEY

    block = _plan_row_writes(_approve(monkeypatch, _result()))[-1][DELIVERY_APPROVAL_KEY]
    assert block["pipeline_artifact_signature"] == "a" * 64


def test_a_tampered_artifact_rolls_the_whole_approval_back(monkeypatch, caplog):
    from app.features.plan_generation.domain.errors import SignedArtifactMismatch

    artifact = _artifact()
    artifact["plan"]["phases"][0]["phase_number"] = 2
    db = _Tx()
    with caplog.at_level(logging.ERROR), pytest.raises(SignedArtifactMismatch):
        _approve(monkeypatch, _result(artifact), db)
    assert db.committed == [] and db.pending == [], "no rehab_plans row, no approval record"
    assert db.rollbacks >= 1
    errors = [record for record in caplog.records if record.levelno == logging.ERROR]
    assert errors and "job-1" in errors[-1].getMessage()
    assert _MARKER not in caplog.text, "the log names the job, never the plan"


def test_a_tampered_artifact_answers_409_and_tells_the_doctor_to_generate_again():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.features.plan_generation.api.exception_handlers import register

    artifact = _artifact()
    artifact["plan"]["phases"][0]["phase_number"] = 2
    app = FastAPI()
    register(app)

    @app.post("/approve")
    def approve():
        verified_pipeline_signature({"__meta": {"artifact": artifact}})

    response = TestClient(app).post("/approve")
    assert response.status_code == 409
    assert response.json()["code"] == "SIGNED_ARTIFACT_MISMATCH"
    assert "generate the plan again" in response.json()["message"].lower()


def test_an_uzbek_latin_result_keeps_the_artifact_exactly_as_signed():
    """The worker rewrites every string of an Uzbek-Latin result to the real
    oʻ/gʻ letters. The signed artifact must not be rewritten with it, or every
    such plan would be refused at approval as tampered."""
    from app.features.plan_generation.application.ports import GenerationOutcome
    from app.features.plan_generation.domain.entities import (
        Actions, DietPlan, Exercise, GeneratedPlan, Phase, PlanMetadata,
    )
    from app.features.plan_generation.jobs.worker import _outcome_to_result

    plan = GeneratedPlan(
        plan_metadata=PlanMetadata(
            patient_name="X", patient_id="0", diagnosis_short="t", start_date="2026-05-05",
            post_discharge_cap_weeks=0, post_discharge_note="x",
        ),
        phases=[Phase(phase_number=1, phase_name="x", duration="1-2", goal="g", exercises=[Exercise(name="A")])],
        diet_plan=DietPlan(),
        actions=Actions(approve_button="A", edit_button="E", reject_button="R"),
        output_language="uz",
    )
    artifact = _signed({"phases": [{"phase_name": "O'ng oyoq, to'liq yuklama"}]})
    outcome = GenerationOutcome(
        plan=plan, llm_input_tokens=0, llm_output_tokens=0, llm_cache_read_tokens=0,
        llm_latency_ms=0, estimated_cost_usd=0.0, ai_suggested_exercise_count=0, artifact=artifact,
    )
    result = _outcome_to_result(outcome)
    assert verified_pipeline_signature(result) == artifact["artifact_signature"]
