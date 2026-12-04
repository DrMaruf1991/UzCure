"""The published plan-review contract matches what the API serves (contract/*.json).

* The committed schemas and fixtures are exactly what
  scripts/build_plan_review_contract.py generates from the models and the real
  router: a model or projection change without a regenerated contract fails.
* Every GET /plans/jobs/{id} body of every scenario validates against the
  committed schema, and every committed fixture does.
* Over HTTP, an Approve of the shown revision with an empty request body is
  refused with the first `review.readiness` blocker, or approved when there is
  none.
* Every ApprovalRefusal member has a declared details shape and a fixture, and
  every raise site in app/ writes only declared detail keys.
* The fields the deployed web client (8d958b71) reads are all still served.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from app.features.plan_generation.api.review_schemas import REFUSAL_DETAILS
from app.features.plan_generation.domain.approval_refusals import REASONS
from tests.features.plan_generation.contract.scenarios import SCENARIOS, result_of, route_client

ROOT = Path(__file__).resolve().parents[4]
CONTRACT = ROOT / "contract"


def _validator(name: str) -> Draft202012Validator:
    return Draft202012Validator(json.loads((CONTRACT / name).read_text(encoding="utf-8")))


def _errors(validator: Draft202012Validator, body) -> list[str]:
    return [f"{'/'.join(map(str, e.absolute_path))}: {e.message}" for e in validator.iter_errors(body)]


def test_the_committed_contract_is_what_the_server_generates():
    import importlib.util

    spec = importlib.util.spec_from_file_location("build_contract", ROOT / "scripts" / "build_plan_review_contract.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.unpinned() == [], (
        "the contract is the deployed server's: run this in the pinned environment "
        "(pip install -r requirements.txt -r requirements-dev.txt)"
    )
    generated = module.build()
    drift = [
        name for name, text in generated.items()
        if not (CONTRACT / name).exists() or (CONTRACT / name).read_text(encoding="utf-8") != text
    ]
    assert drift == [], "regenerate: python scripts/build_plan_review_contract.py"
    # fixtures/patient/ is written by the host-route generator in the assembled
    # tree (scripts/build_patient_history_contract.py) and checked there by
    # tests/integration/test_patient_history_contract.py.
    committed = {p.relative_to(CONTRACT).as_posix() for p in CONTRACT.rglob("*.json")
                 if not p.relative_to(CONTRACT).as_posix().startswith("fixtures/patient/")}
    assert committed == set(generated), "a committed contract file no generator writes"


def test_every_committed_fixture_validates():
    jobs, refusals = _validator("plan-review.schema.json"), _validator("refusal-envelope.schema.json")
    for path in sorted((CONTRACT / "fixtures" / "jobs").glob("*.json")):
        body = json.loads(path.read_text(encoding="utf-8"))
        body.pop("fixture")
        assert _errors(jobs, body) == [], path.name
    for path in sorted((CONTRACT / "fixtures" / "refusals").glob("*.json")):
        assert _errors(refusals, json.loads(path.read_text(encoding="utf-8"))) == [], path.name


@pytest.fixture
def api(monkeypatch):
    return route_client(monkeypatch)


@pytest.mark.parametrize("s", [s for s in SCENARIOS if s.via_route], ids=lambda s: s.name)
def test_the_job_read_serves_the_contract_and_approve_agrees_with_it(api, s):
    client, factory = api
    from tests.features.plan_generation.api import review_route_harness as harness

    harness.add_job(factory, job_id="contract-job", result=result_of(s), status=s.status, edit_count=s.edit_count,
                    request_payload={"output_language": s.language})
    body = client.get("/api/plans/jobs/contract-job").json()
    assert _errors(_validator("plan-review.schema.json"), body) == []
    ready = body["review"]["readiness"]
    artifact = ((result_of(s) or {}).get('__meta') or {}).get('artifact') or {}
    response = client.post("/api/plans/jobs/contract-job/approve", json={
        "expected_edit_count": body["edit_count"],
        "expected_master_revision": (artifact.get('clinical_master') or {}).get('revision'),
    })
    if ready["approvable"]:
        assert response.status_code == 201, response.text
        return
    first = ready["blockers"][0]
    refusal = response.json()
    assert response.status_code == 409
    assert (refusal["reason"], refusal["details"]) == (first["reason"], first["details"])
    assert _errors(_validator("refusal-envelope.schema.json"), refusal) == []


def test_every_refusal_reason_has_a_details_shape_and_a_fixture():
    assert set(REFUSAL_DETAILS) == set(REASONS)
    fixtures = {p.stem for p in (CONTRACT / "fixtures" / "refusals").glob("*.json")}
    assert fixtures == set(REASONS) | {"CRITICAL_ACK_REQUIRED"}


def _detail_keys(node: ast.Call) -> set[str] | None:
    """The keys a raise site writes into `details`, when it states them literally."""
    for keyword in node.keywords:
        if keyword.arg != "details":
            continue
        value = keyword.value
        if isinstance(value, ast.Dict):
            return {k.value for k in value.keys if isinstance(k, ast.Constant)}
        if isinstance(value, ast.Call) and getattr(value.func, "id", "") == "_validation_details":
            return {"loc", "type"}
        if isinstance(value, ast.Call) and getattr(value.func, "id", "") == "dict":
            return None  # forwarded from a Blocker, whose details are typed by readiness
    return set()


def test_every_raise_site_writes_only_its_reasons_declared_details():
    undeclared = []
    for path in sorted((ROOT / "app").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", None)) == "JobNotApprovable"):
                continue
            reason = next((k.value for k in node.keywords if k.arg == "reason"), None)
            if not (isinstance(reason, ast.Attribute) and reason.attr in REFUSAL_DETAILS):
                continue  # computed reasons: state_reason (status) and DispositionsIncomplete (finding_ids)
            keys = _detail_keys(node)
            if keys is None:
                continue
            declared = set(REFUSAL_DETAILS[reason.attr].model_fields)
            if not keys <= declared:
                undeclared.append(f"{path.relative_to(ROOT)}:{node.lineno} {reason.attr} {sorted(keys - declared)}")
    assert undeclared == []


# The keys of the job read the deployed web client reads (8d958b71); an
# additive contract keeps every one.
_SERVED_BEFORE = {
    "timing", "job_id", "status", "progress_step", "episode_status", "condition", "escalation_level",
    "escalation_reasons", "verdict", "is_actionable", "liveness", "worker_id", "heartbeat_age_seconds",
    "attempt_count", "stage_usage", "stage_timeline", "clinical_stages", "cost_is_partial",
    "unknown_usage_calls", "phases", "patient_id", "plan_id", "output_language", "edit_count",
    "has_original_result", "result", "error_code", "failure_class", "outcome_kind", "retryable",
    "server_time", "error_detail", "error_message", "self_report", "created_at", "started_at", "completed_at",
}
_TIMING_KEYS = {
    "contract_version", "clock_origin", "observed_at", "admitted_at", "first_dispatch_at",
    "current_attempt_started_at", "current_attempt_run_seconds", "current_attempt_elapsed_seconds",
    "queue_seconds", "run_seconds", "end_to_end_seconds", "episode_started_at", "episode_first_dispatch_at",
    "episode_queue_seconds", "episode_run_seconds", "episode_elapsed_seconds", "slo_objective_seconds",
    "slo_exceeded", "episode_slo_exceeded", "intervals_known", "timing_issues",
    "machine_generation_complete", "four_language_completion_seconds", "four_language_slo_met",
    "wait_seconds", "generation_seconds", "episode_wait_seconds", "objective_met", "outcome",
}


def test_the_read_keeps_every_field_it_served(api):
    client, factory = api
    from tests.features.plan_generation.api import review_route_harness as harness

    harness.add_job(factory, job_id="compat-job", result=harness.plan())
    body = client.get("/api/plans/jobs/compat-job").json()
    assert _SERVED_BEFORE <= set(body)
    assert set(body["timing"]) == _TIMING_KEYS


def test_timing_declares_every_key_the_engine_writes():
    from app.features.plan_generation.api.review_schemas import GenerationTiming
    from app.features.plan_generation.application.generation_timing import generation_timing

    written = generation_timing(created_at=None, completed_at=None, status="queued", events=[],
                                manual_retry_event="manual_retry")
    assert set(written) == set(GenerationTiming.model_fields) == _TIMING_KEYS
    expired = json.loads((CONTRACT / "fixtures" / "jobs" / "expired_timing.json").read_text(encoding="utf-8"))
    assert expired["timing"]["slo_exceeded"] is True
    assert expired["timing"]["end_to_end_seconds"] > expired["timing"]["slo_objective_seconds"]


def test_the_served_delivery_reasons_are_exactly_the_binders_refusal_codes():
    from typing import get_args

    from app.features.plan_generation.api.review_schemas import ExerciseMedia
    from app.features.plan_generation.application.pipeline.registry_binding import NATIVE_MEDIA_REASON_CODES

    annotation = ExerciseMedia.model_fields["delivery_reason"].annotation
    literal = next(a for a in get_args(annotation) if a is not type(None))
    assert set(get_args(literal)) == set(NATIVE_MEDIA_REASON_CODES)


def test_the_media_lifecycle_is_served_as_the_projection_decides():
    body = json.loads((CONTRACT / "fixtures" / "jobs" / "all_media_states.json").read_text(encoding="utf-8"))
    states = [row["media"]["state"] for row in body["review"]["exercises"]]
    assert states == ["bound", "awaiting_confirmation", "unavailable", "not_required", "unavailable", "bound"]
    # The media lifecycle (root V1, owner media rules 2026-10-11): `state` is its
    # legacy projection. The sixth exercise is an approved library video bound at
    # generation and released by the plan approval (no per-exercise confirmation).
    statuses = [row["media"]["status"] for row in body["review"]["exercises"]]
    assert statuses == ["doctor_url_confirmed_awaiting_approval", "doctor_url_previewable", "none",
                        "not_required", "none", "library_bound"]
    # A reviewed registry video that native delivery refused is unavailable for the
    # patient but is NOT "no video": its exact reason is served (staging 2026-10-10).
    reasons = [row["media"]["delivery_reason"] for row in body["review"]["exercises"]]
    assert reasons == [None, None, None, None, "NATIVE_MEDIA_STORAGE_UNAVAILABLE", None]
    assert body["result"]["phases"][0]["exercises"][5]["video_url"].endswith("/media/asset-f/content")
    # bound means the patient receives the video: the read still carries it
    assert body["result"]["phases"][0]["exercises"][0]["video_url"]
    # A missing video is never a task (media rule 2, UI-R9): no media question is a
    # review record; the state above is the exercise's own.
    assert not [i for i in body["review"]["decision_queue"] + body["review"]["notes"] if i["kind"] == "media"]


_UNRECORDED = {
    "registry_safety_both_not_recorded": ("REGISTRY_SAFETY_METADATA_NOT_RECORDED",
                                          {"contraindications": "not_recorded", "precautions": "not_recorded"}),
    "registry_safety_contraindications_not_recorded": ("REGISTRY_CONTRAINDICATIONS_NOT_RECORDED",
                                                       {"contraindications": "not_recorded", "precautions": "recorded"}),
    "registry_safety_precautions_not_recorded": ("REGISTRY_PRECAUTIONS_NOT_RECORDED",
                                                 {"contraindications": "recorded", "precautions": "not_recorded"}),
}


@pytest.mark.parametrize("name", sorted(_UNRECORDED))
def test_unrecorded_registry_safety_is_served_as_a_finding_and_on_its_binding(name):
    """What the frontend reads for P6 (audit 2026-10-06): the finding row, its
    non-blocking queue item, and the binding's per-field recording state. The
    model-facing `recording_state` never reaches the read."""
    code, recording = _UNRECORDED[name]
    body = json.loads((CONTRACT / "fixtures" / "jobs" / f"{name}.json").read_text(encoding="utf-8"))
    [finding] = [f for f in body["result"]["findings"] if f["code"] == code]
    # REWRITTEN 2026-10-11 (root G-A, alert_severity.py:52-57): a PROCEED row is
    # the plan's record, never an amber alarm; it is an editable field of the
    # exercise (gate), not a task (minimum safety layer).
    assert (finding["claim_path"], finding["outcome"], finding["message_key"], finding["alert_severity"],
            finding["gate"]) == ("phases.0.exercises.0", "PROCEED", f"finding.{code}", "none", "editable_field")
    assert finding["detail"] and finding["detail_language"] == "en" and finding["subject"] == "Exercise 1"
    assert not [i for i in body["review"]["decision_queue"] if i["code"] == code]  # a note, never a decision
    [item] = [i for i in body["review"]["notes"] if i["code"] == code]
    assert (item["kind"], item["blocks_approval"], item["targets"], item["finding_ids"]) == (
        "finding_group", False, ["phases.0.exercises.0"], [finding["finding_id"]])
    [binding] = body["result"]["__meta"]["safety"]["media_bindings"]
    assert (binding["claim_path"], binding["safety_metadata_recording"]) == ("phases.0.exercises.0", recording)
    assert "recording_state" not in json.dumps(body)


def test_unrecorded_registry_safety_is_told_in_each_plan_language():
    details = {}
    for language in ("en", "ru", "uz", "uz_cyrl"):
        body = json.loads((CONTRACT / "fixtures" / "jobs" / f"registry_safety_all_kinds_{language}.json")
                          .read_text(encoding="utf-8"))
        rows = {f["code"]: f for f in body["result"]["findings"]}
        assert set(rows) == {code for code, _ in _UNRECORDED.values()}
        assert {r["detail_language"] for r in rows.values()} == {language.replace("_", "-")}
        details[language] = tuple(rows[code]["detail"] for code, _ in _UNRECORDED.values())
    assert len({d for texts in details.values() for d in texts}) == 12


def _handled(exc) -> tuple[int, dict]:
    """The body the production handler answers for a raised domain error."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.features.plan_generation.api.exception_handlers import register

    app = FastAPI()
    register(app)

    @app.get("/raise")
    def _raise():
        raise exc

    response = TestClient(app).get("/raise")
    return response.status_code, response.json()


def _every_review_refusal():
    from app.features.plan_generation.domain import CriticalAckRequired, JobNotApprovable

    for path in sorted((CONTRACT / "fixtures" / "refusals").glob("*.json")):
        fixture = json.loads(path.read_text(encoding="utf-8"))
        if fixture["code"] == "CRITICAL_ACK_REQUIRED":
            yield path.stem, CriticalAckRequired("an English sentence for the server log"), fixture
        else:
            yield path.stem, JobNotApprovable("an English sentence for the server log",
                                              reason=fixture["reason"], details=fixture["details"]), fixture


def test_every_review_refusal_answers_the_one_envelope():
    """Every ApprovalRefusal member and the critical acknowledgement: 409,
    {code, reason, message: reason, details}, as its fixture, inside the schema.
    The English sentence never leaves the server."""
    validator = _validator("refusal-envelope.schema.json")
    seen = set()
    for name, exc, fixture in _every_review_refusal():
        status, body = _handled(exc)
        assert status == 409, name
        assert body == fixture, name
        assert set(body) == {"code", "reason", "message", "details"} and body["message"] == body["reason"]
        assert _errors(validator, body) == [], name
        seen.add(body["reason"])
    assert seen == set(REASONS) | {"CRITICAL_ACK_REQUIRED"}


def test_the_critical_acknowledgement_keeps_its_code():
    from app.features.plan_generation.domain import CriticalAckRequired

    _, body = _handled(CriticalAckRequired("x"))
    assert (body["code"], body["reason"], body["message"], body["details"]) == (
        "CRITICAL_ACK_REQUIRED", "CRITICAL_ACK_REQUIRED", "CRITICAL_ACK_REQUIRED", {})
