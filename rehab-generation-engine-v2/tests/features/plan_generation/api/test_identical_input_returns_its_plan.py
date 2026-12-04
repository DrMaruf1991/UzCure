"""An identical Generate is answered by the plan it already produced (HX C-C4).

HX C-C4, D-16, A F8#12 (decision): an identical Generate (same input hash) for
a patient whose plan from that input succeeded returns that plan without a
paid call; a new paid run needs the doctor's explicit Regenerate. Forensic:
17 input hashes re-bought 48 times ($18.66-20.83).

Driven through the real POST /jobs handler, the real enqueue_submission and
job repository on SQLite; only the chart capture is counted and the worker
schedule recorded.
"""

from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace

import pytest
from fastapi import Response
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 - registers every mapper the models refer to
from app.features.plan_generation.api import routes
from app.features.plan_generation.api.schemas import GeneratePlanRequestDTO
from app.models.plan_generation_job import PlanGenerationJob
from app.features.plan_generation.infrastructure import request_receipts
from tests.support import create_sqlite_schema

CASE = (
    "Right knee replacement, day 5: seventy year old man, weight bearing as tolerated, "
    "pain four of ten, walking with a frame, cleared for early mobilisation."
)


@pytest.fixture
def world(monkeypatch):
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_sqlite_schema(engine)
    session = sessionmaker(bind=engine)()
    captured: list[int] = []
    scheduled: list[str] = []

    async def snapshot(db, *, patient_id, **_):
        captured.append(patient_id)
        return {}

    monkeypatch.setattr(routes, "assemble_patient360_snapshot", snapshot)
    monkeypatch.setattr(routes, "assert_patient_access", lambda *args: None)
    monkeypatch.setattr(routes, "_assert_within_plan_limit", lambda *args: None)
    monkeypatch.setattr(routes, "schedule_job", lambda job_id, payload: scheduled.append(job_id))
    yield SimpleNamespace(db=session, captured=captured, scheduled=scheduled)
    session.close()
    engine.dispose()


def generate(world, *, doctor_id=7, case=CASE, regenerate=False, key=None):
    response = Response()
    response.status_code = None
    body = GeneratePlanRequestDTO(
        patient_id=1, case_history_text=case, output_language="en", regenerate=regenerate
    )
    result = asyncio.run(
        routes.enqueue_plan_job(
            request=None,
            body=body,
            response=response,
            idempotency_key=key,
            db=world.db,
            current_user=SimpleNamespace(id=doctor_id, role="doctor"),
            clinic_id=1,
        )
    )
    return result, (response.status_code or 202)


def _set_status(world, job_id, status, *, contract_version=None, bindings=()):
    """Finish a job as the engine does: its stored result names the contract and the registry rows it bound."""
    from app.features.plan_generation.engine_identity import CONTRACT_VERSION
    from app.features.plan_generation.infrastructure.candidate_checkpoint import candidate_contract_hash

    job = world.db.get(PlanGenerationJob, job_id)
    job.status = status
    if status in ("succeeded", "approving", "approved"):
        job.result_json = {"__meta": {
            "artifact": {"contract_version": contract_version or CONTRACT_VERSION,
                         "candidate_contract_hash": candidate_contract_hash()},
            "safety": {"media_bindings": [dict(b) for b in bindings]},
        }}
    world.db.commit()


def _registry(monkeypatch, rows):
    """The registry as today's engine reads it: {exercise_id: content sha} of ACTIVE rows (SQLite has no
    exercise_library table: its ARRAY columns are PostgreSQL-only; the real read is the PG test below)."""
    monkeypatch.setattr(request_receipts, "_current_registry_hashes",
                        lambda db, ids: {i: rows[i] for i in ids if i in rows})


# ── HX C-C4 ───────────────────────────────────────────────────────────────


def test_identical_input_after_success_returns_that_plan_with_no_new_run(world):
    first, _ = generate(world)
    _set_status(world, first.job_id, "succeeded")
    again, code = generate(world)
    assert (again.job_id, again.status, again.reused, code) == (first.job_id, "succeeded", True, 200)
    assert world.scheduled == [first.job_id], "an identical input was bought again"
    assert world.db.query(PlanGenerationJob).count() == 1


def test_the_doctors_regenerate_buys_a_new_run(world):
    first, _ = generate(world)
    _set_status(world, first.job_id, "succeeded")
    fresh, code = generate(world, regenerate=True)
    assert fresh.job_id != first.job_id and not fresh.reused and code == 202
    assert world.scheduled == [first.job_id, fresh.job_id]


def test_changed_input_or_an_unfinished_answer_runs_again(world):
    first, _ = generate(world)
    _set_status(world, first.job_id, "succeeded")
    changed, _ = generate(world, case=CASE + " New: swelling since yesterday.")
    assert changed.job_id != first.job_id and not changed.reused
    _set_status(world, changed.job_id, "failed")
    # A failed, rejected or cancelled run produced no plan to return (RC-4: no
    # cooldown; adoption already re-buys only the failed stage).
    retried, _ = generate(world, case=CASE + " New: swelling since yesterday.")
    assert retried.job_id not in (first.job_id, changed.job_id) and not retried.reused


def test_an_approved_plan_from_identical_input_is_returned(world):
    first, _ = generate(world)
    _set_status(world, first.job_id, "approved")
    again, _ = generate(world)
    assert again.reused and again.job_id == first.job_id and again.status == "approved"


# ── A stored plan answers an identical request only if today's engine would build it the same way ──


def test_a_plan_from_an_older_engine_contract_is_not_returned(world):
    first, _ = generate(world)
    _set_status(world, first.job_id, "succeeded", contract_version="rehab-llm-functions/0.9.0")
    again, code = generate(world)
    assert again.job_id != first.job_id and not again.reused and code == 202
    assert world.scheduled == [first.job_id, again.job_id]


def test_a_plan_whose_bound_exercise_changed_in_the_registry_is_not_returned(world, monkeypatch):
    first, _ = generate(world)
    _set_status(world, first.job_id, "succeeded",
                bindings=[{"registry_id": "STROKE_STS_001", "registry_content_sha256": "sha-as-bound"}])
    _registry(monkeypatch, {"STROKE_STS_001": "sha-after-correction"})  # instructions corrected since
    again, _ = generate(world)
    assert again.job_id != first.job_id and not again.reused


def test_a_plan_whose_bound_exercise_was_retired_is_not_returned(world, monkeypatch):
    first, _ = generate(world)
    _set_status(world, first.job_id, "succeeded",
                bindings=[{"registry_id": "STROKE_STS_001", "registry_content_sha256": "sha-as-bound"}])
    _registry(monkeypatch, {})  # the row is no longer active
    again, _ = generate(world)
    assert again.job_id != first.job_id and not again.reused


def test_a_plan_whose_bound_exercises_are_unchanged_is_returned(world, monkeypatch):
    first, _ = generate(world)
    _set_status(world, first.job_id, "succeeded",
                bindings=[{"registry_id": "STROKE_STS_001", "registry_content_sha256": "sha-as-bound"}])
    _registry(monkeypatch, {"STROKE_STS_001": "sha-as-bound"})
    again, code = generate(world)
    assert again.reused and again.job_id == first.job_id and code == 200


@pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="exercise_library has PostgreSQL ARRAY columns (TEST_DATABASE_URL)")
def test_the_registry_read_uses_the_engines_own_content_hash_and_only_active_rows():
    from app.db.database import SessionLocal
    from app.features.plan_generation.infrastructure.exercise_repo import _row_to_registry
    from app.models.exercise_library import ExerciseLibrary

    db = SessionLocal()
    try:
        row = ExerciseLibrary(exercise_id="E29_REUSE_STS_001", canonical_name="Sit To Stand", specialty="neuro",
                              is_active=True, body_region="GENERAL", applicable_conditions=["stroke_ischemic"],
                              video_status="placeholder", quality_score=100, difficulty_rank=None,
                              instructions={"en": "Stand up from the chair."})
        db.add(row)
        db.commit()
        expected = _row_to_registry(row).registry_content_sha256
        assert request_receipts._current_registry_hashes(db, ["E29_REUSE_STS_001"]) == {"E29_REUSE_STS_001": expected}
        row.is_active = False
        db.commit()
        assert request_receipts._current_registry_hashes(db, ["E29_REUSE_STS_001"]) == {}
    finally:
        db.query(ExerciseLibrary).filter_by(exercise_id="E29_REUSE_STS_001").delete()
        db.commit()
        db.close()


@pytest.mark.parametrize("fingerprint", [None, "stale-contract-fingerprint"])
def test_missing_or_changed_structural_contract_never_reuses_paid_plan(world, fingerprint):
    from copy import deepcopy
    first, _ = generate(world)
    _set_status(world, first.job_id, "succeeded")
    job = world.db.get(PlanGenerationJob, first.job_id)
    result = deepcopy(job.result_json)
    if fingerprint is None:
        result["__meta"]["artifact"].pop("candidate_contract_hash")
    else:
        result["__meta"]["artifact"]["candidate_contract_hash"] = fingerprint
    job.result_json = result
    world.db.commit()
    again, code = generate(world)
    assert not again.reused and again.job_id != first.job_id and code == 202


@pytest.mark.parametrize("outcome,reused", [
    ("completed_four_language", True),
    # Staging reached no four-language plan (0/4, 2026-10-10): an incomplete draft is still
    # this input's plan. 79d4fce reused only completed plans, so every identical submit
    # bought a second generation.
    ("draft_incomplete", True),
    # A technical stop is not the input's answer (S2): the request runs again.
    ("stopped_technical", False),
])
def test_the_persisted_outcome_decides_reuse_and_only_a_technical_stop_runs_again(world, outcome, reused):
    first, _ = generate(world)
    _set_status(world, first.job_id, "succeeded")
    job = world.db.get(PlanGenerationJob, first.job_id)
    job.outcome = outcome
    world.db.commit()
    again, code = generate(world)
    assert (again.reused, again.job_id == first.job_id, code) == (reused, reused, 200 if reused else 202)
