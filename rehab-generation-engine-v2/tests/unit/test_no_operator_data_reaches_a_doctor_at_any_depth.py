"""No model, provider, token count or cost reaches a doctor, at any depth (review I2).

The routes stripped the operator keys at the top of `__meta` only. The
three-layer pipeline stores the same data deeper: `__meta.safety` carries the
call accounting (cost, tokens), the aborted attempts (model, cost) and the
per-stage routing (models, provider); `__meta.budget` and the self-check name
the models; a held result spreads the safety block at its top level; and the
poll's `stage_usage` carries tokens and dollars per stage. Every value below is
a sentinel planted where the pipeline writes it; none may reach a response.

The keys a client reads survive: the web client's verification section and
`scripts/check-every-run-states-its-condition.mjs` read the call counts, the
routing rows' `calls`/`layer`, the completeness flags and `self_check`.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

MODEL, PROVIDER, COST, TOKENS = "sentinel-model-x", "sentinel-provider-x", 31.4159, 271828
_OPERATOR_KEYS = {
    "model",
    "models",
    "provider",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "reasoning_tokens",
    "estimated_cost_usd",
    "derived_for_model",
    "configured_model",
    "actual_model",
}


def _safety() -> dict:
    """`candidate_safety_meta`, with operator values where the pipeline puts them."""
    return {
        "pipeline": "three-layer",
        "logical_layers": ["assess_patient_context"],
        "physical_calls": 2,
        "physical_call_accounting": {
            "physical_calls": 2,
            "per_stage": {"assess_patient_context": 2},
            "unknown_usage_calls": 0,
            "cost_is_partial": False,
            "estimated_cost_usd": COST,
            "input_tokens": TOKENS,
            "output_tokens": TOKENS,
            "cache_read_tokens": TOKENS,
            "latency_ms": 900,
        },
        "aborted_attempts": [
            {
                "stage": "assess_patient_context",
                "outcome": "aborted",
                "latency_ms": 5,
                "model": MODEL,
                "estimated_cost_usd": COST,
            }
        ],
        "routing": {
            "assess_patient_context": {
                "layer": "assess_patient_context",
                "calls": 2,
                "models": [MODEL],
                "provider": PROVIDER,
                "latency_ms": 900,
            },
            "complexity_class": "routine",
        },
        "clamps": [{"exercise_id": "ex-1", "changes": ["reps 1->3"]}],
        "media_bindings": [],
    }


def _succeeded() -> dict:
    return {
        "verdict": "proceed",
        "phases": [{"phase_number": 1, "phase_name": "early", "exercises": []}],
        "__meta": {
            "model": MODEL,
            "provider": PROVIDER,
            "input_tokens": TOKENS,
            "estimated_cost_usd": COST,
            "safety": _safety(),
            "budget": {
                "derived_for_model": MODEL,
                "configured_model": MODEL,
                "actual_model": MODEL,
                "matches": True,
                "headroom_s": 1.0,
            },
            "routing": {
                "complexity_class": "routine",
                "plan_route": {"tier": "t1", "model": MODEL},
            },
            "self_check": {
                "ok": False,
                "checked": ["budget"],
                "violations": [
                    {
                        "code": "budget_model_mismatch",
                        "detail": {"derived_for_model": MODEL, "actual_model": MODEL},
                    }
                ],
            },
        },
    }


def _held() -> dict:
    """`clinical_context_assessment`: the safety block spread at its top level."""
    return {
        "artifact_type": "clinical_context_assessment",
        "verdict": "insufficient_information",
        "required_clinician_inputs": ["Confirm the current status."],
        "findings": [],
        **_safety(),
    }


_STAGE_USAGE = {
    "assess_patient_context": {
        "calls": 2,
        "physical_calls": 2,
        "latency_ms": 900,
        "input_tokens": TOKENS,
        "output_tokens": TOKENS,
        "cache_read_tokens": TOKENS,
        "reasoning_tokens": TOKENS,
        "estimated_cost_usd": COST,
        "unknown_usage_calls": 0,
        "cost_is_partial": False,
    }
}


def _keys(value) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in _keys(v)}
    if isinstance(value, list):
        return {k for v in value for k in _keys(v)}
    return set()


def _assert_operator_free(body: str) -> None:
    for planted in (MODEL, PROVIDER, str(COST), str(TOKENS)):
        assert planted not in body, f"{planted} reached the doctor"
    leaked = _keys(json.loads(body)) & _OPERATOR_KEYS
    assert not leaked, f"operator keys reached the doctor: {sorted(leaked)}"


def _poll(monkeypatch, status: str, result: dict) -> dict:
    from app.features.plan_generation.api import routes
    from app.features.plan_generation.application.ports import JobRecord

    record = JobRecord(
        job_id="job-1",
        status=status,
        progress_step="done",
        result=result,
        error_code=None,
        error_message=None,
        created_at="2026-09-13T10:00:00Z",
        started_at=None,
        completed_at="2026-09-13T10:05:00Z",
        stage_usage=_STAGE_USAGE,
    )

    class Repository:
        def __init__(self, db):
            pass

        async def get(self, **scope):
            return record

        async def poll_fingerprint(self, **scope):
            return (record.status, record.progress_step, None, 0)

    monkeypatch.setattr(routes, "SqlJobRepo", Repository)
    # Historical fixture has no durable clinical-stage event rows.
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
            job_id="job-1",
            if_none_match=None,
            db=None,
            current_user=SimpleNamespace(id=9),
            clinic_id=3,
        )
    )
    body = response.body.decode("utf-8")
    _assert_operator_free(body)
    return json.loads(body)


def test_the_poll_carries_no_operator_data_and_keeps_what_clients_read(monkeypatch):
    body = _poll(monkeypatch, "succeeded", _succeeded())

    meta = body["result"]["__meta"]
    accounting = meta["safety"]["physical_call_accounting"]
    assert (accounting["physical_calls"], accounting["unknown_usage_calls"]) == (2, 0)
    assert accounting["per_stage"] == {"assess_patient_context": 2}
    assert accounting["cost_is_partial"] is False
    assert meta["safety"]["clamps"] == [{"exercise_id": "ex-1", "changes": ["reps 1->3"]}]
    # The generation record the removed verification block read stays with
    # operators (2026-10-01): routing, the self-check and the S3-only safety keys.
    assert "routing" not in meta["safety"]
    assert "routing" not in meta and "completed_at" not in meta
    # The self-check approval waits on is read through its doctor-safe projection
    # (v2-api-contract gap 5): the code, never the operator's detail (model names).
    assert meta["self_check"] == {
        "ok": False,
        "checked": ["budget"],
        "violations": [{"code": "budget_model_mismatch", "paths": [], "words": []}],
        "awaiting_doctor": ["budget_model_mismatch"],
    }
    assert body["stage_usage"]["assess_patient_context"]["calls"] == 2
    assert body["cost_is_partial"] is False


def test_a_held_poll_carries_no_operator_data(monkeypatch):
    body = _poll(monkeypatch, "needs_clinician_input", _held())

    assert body["result"]["required_clinician_inputs"] == ["Confirm the current status."]
    assert body["result"]["physical_call_accounting"]["physical_calls"] == 2
    assert body["result"]["hold"]["kind"] == "clinical"


def test_the_pre_edit_original_carries_no_operator_data(monkeypatch):
    from app.features.plan_generation.api import routes

    class Repository:
        def __init__(self, db):
            pass

        async def get_original_result(self, **scope):
            return _succeeded()

    monkeypatch.setattr(routes, "SqlJobRepo", Repository)
    # Historical fixture has no durable clinical-stage event rows.
    monkeypatch.setattr(
        "app.features.plan_generation.infrastructure.clinical_stages._projection_events",
        lambda db, job_id: [],
    )
    monkeypatch.setattr(
        "app.features.plan_generation.infrastructure.clinical_stages.clinical_stages",
        lambda db, job_id, *, events=None: [],
    )
    response = asyncio.run(
        routes.get_original_plan(
            job_id="job-1", db=None, current_user=SimpleNamespace(id=9), clinic_id=3
        )
    )
    _assert_operator_free(response.body.decode("utf-8"))


def test_the_plan_detail_carries_no_operator_data():
    """`ai_raw_response` stores the job result without the artifact only."""
    from app.api.endpoints import plan_save
    from app.models.plan_exercise import PlanExercise
    from app.models.rehab_plan import RehabPlan
    from tests.api.test_doctor_plans import _FakeDB

    db = _FakeDB()
    db.set_result(
        RehabPlan,
        SimpleNamespace(
            id=41,
            patient_id=1,
            doctor_id=9,
            status="approved",
            diagnosis="d",
            clinical_interpretation=None,
            ai_raw_response=_succeeded(),
        ),
    )
    db.set_result(PlanExercise, [])
    response = plan_save.get_full_plan(
        plan_id=41, current_user=SimpleNamespace(id=9, role="doctor"), db=db, clinic_id=3
    )
    body = json.dumps(response, default=str)
    _assert_operator_free(body)
    assert response["plan"]["ai_generated_plan"]["__meta"]["safety"]["clamps"], "the audit stays"
