"""The doctor's job read carries no retrieval/catalogue audit no screen reads (L-18, F-G06).

Forensic 2026-10-01: the final doctor view was 107,709 B and 48.6 KB of it was
`evidence_query_audit` and `registry_targeting` (with the evidence-need routing
and the offered pool ids beside them), none of which the web client reads. The
values stay stored for operators; the doctor's projection leaves them out, in
`__meta.safety` and at a held result's top level, while every key a screen
reads stays.
"""

from __future__ import annotations

import json

import pytest

from tests.features.plan_generation.api import review_route_harness as harness

UNREAD = ("evidence_query_audit", "evidence_need_routing", "registry_targeting", "registry_pool_ids")
AUDIT = {
    "evidence_query_audit": [
        {"kind": "pubmed_dispatch", "query": "knee osteoarthritis exercise", "http_requests": [{"request_id": f"r{i}", "attempt": 1}]}
        for i in range(40)
    ],
    "evidence_need_routing": [{"need": "exercise", "route": "registry"}],
    "registry_targeting": {"condition_keywords": ["knee"], "functional_targets": ["stairs"]},
    "registry_pool_ids": [f"EX-{i}" for i in range(40)],
}
READ_BY_SCREENS = {
    "pipeline": "three-layer",
    "media_bindings": [],
    "withheld_paths": ["phases.0.notes"],
    "gates": [{"gate": "recheck", "rechecked": 1}],
    "source_preparation_notices": [],
}


@pytest.fixture
def api(monkeypatch):
    return harness.build(monkeypatch)


def test_a_plan_read_leaves_the_audit_out_and_keeps_what_screens_read(api):
    client, factory = api
    result = harness.plan()
    result["__meta"] = {"safety": {**READ_BY_SCREENS, **AUDIT}}
    harness.add_job(factory, job_id="plan-job", result=result)
    body = client.get("/api/plans/jobs/plan-job").json()
    safety = body["result"]["__meta"]["safety"]
    assert not set(UNREAD) & set(safety), sorted(set(UNREAD) & set(safety))
    for key in READ_BY_SCREENS:
        assert key in safety, key
    # Stored unchanged for operators.
    with factory() as db:
        from app.models.plan_generation_job import PlanGenerationJob

        stored = db.get(PlanGenerationJob, "plan-job").result_json["__meta"]["safety"]
    assert all(key in stored for key in UNREAD)


def test_a_held_result_read_leaves_the_audit_out_of_its_top_level(api):
    client, factory = api
    held = {
        "artifact_type": "clinical_context_assessment",
        "verdict": "insufficient_information",
        "is_actionable": False,
        "required_clinician_inputs": ["Provide the operative side."],
        "uncertainty": [],
        "pipeline": "three-layer",
        **AUDIT,
    }
    harness.add_job(factory, job_id="held-job", result=held, status="needs_clinician_input")
    body = client.get("/api/plans/jobs/held-job").json()
    assert body["status"] == "needs_clinician_input"
    assert not set(UNREAD) & set(body["result"]), sorted(set(UNREAD) & set(body["result"]))
    assert body["result"]["required_clinician_inputs"] == ["Provide the operative side."]
    assert len(json.dumps(body)) < len(json.dumps(AUDIT))
