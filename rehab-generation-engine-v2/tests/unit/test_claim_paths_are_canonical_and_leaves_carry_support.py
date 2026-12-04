"""One spelling for a plan path, and a leaf question that carries its support.

Staging chain eef7c8cb -> 0fc424d0 (golden case 1, 2026-09-05): all three
layers ran, three physical calls each round, and every round held because
the author wrote `plan.phases[0].exercises[0]`, `/plan/phases/0/exercises/0`
and selector paths for the same leaf, the server enumerated
`phases.0.exercises.0`, and the verifier saw bare JSON leaves with no
citations. Thirty "unsupported" claims and fourteen "uncovered" exercises a
round, on a plan whose support existed under another spelling.
"""
from __future__ import annotations

import json

import pytest

from app.features.plan_generation.application.candidate_pipeline import (
    canonical_claim_path,
    with_plan_leaf_claims,
)
from tests.bench import candidate_hooks as h
from tests.unit.test_codex_candidate_findings_wave2_2026_09_05 import run


@pytest.mark.parametrize(
    "written, canonical",
    [
        ("plan.phases[0].exercises[0]", "phases.0.exercises.0"),
        ("/plan/phases/0/exercises/0", "phases.0.exercises.0"),
        ("phases.0.exercises.0", "phases.0.exercises.0"),
        ("plan.reassessment", "reassessment"),
        ("/plan/medication_schedule/5", "medication_schedule.5"),
        ("plan.phases[1].goal", "phases.1.goal"),
        ("statements.3", "statements.3"),
        ("plan.phases[*].exercises[name=Reaching]", "phases[*].exercises[name=Reaching]"),
    ],
)
def test_every_spelling_the_author_used_maps_to_one_path(written, canonical):
    assert canonical_claim_path(written) == canonical


def test_a_leaf_claim_carries_the_authors_support_for_that_leaf():
    plan = h.delivered_plan(["BENCH-EX-0001"])
    statements = [
        {
            "claim_path": "phases.0.exercises.0",
            "text": "this movement suits the patient",
            "provenance": {"channel": "REGISTRY", "registry_id": "BENCH-EX-0001"},
            "support_state": "SUPPORTED",
        },
        {
            "claim_path": "phases.0.exercises.0.reps",
            "text": "ten repetitions is the conservative end of the registry range",
            "provenance": {"channel": "GENERAL_EVIDENCE", "pmid": "90000001"},
            "support_state": "SUPPORTED",
        },
    ]
    out = with_plan_leaf_claims(statements, plan)
    leaves = [s for s in out if s.get("server_leaf")]
    exercise_leaf = next(s for s in leaves if s["claim_path"] == "phases.0.exercises.0")
    assert exercise_leaf["text"].startswith("Plan leaf as authored: ")
    # The leaf is the server's question and keeps server provenance; the
    # author's exact-path statement folds into its support (one claim per leaf).
    assert exercise_leaf["provenance"] == {
        "channel": "DERIVED_STRUCTURE",
        "derivation_rule_id": "server:plan-leaf",
    }
    assert sum(1 for s in out if s["claim_path"] == "phases.0.exercises.0") == 1
    cited = {json.dumps(x["provenance"], sort_keys=True) for x in exercise_leaf["support"]}
    assert json.dumps({"channel": "REGISTRY", "registry_id": "BENCH-EX-0001"}, sort_keys=True) in cited
    assert any("ten repetitions" in x["text"] for x in exercise_leaf["support"])
    # The sub-path statement stays a claim of its own as well.
    assert any(s["claim_path"] == "phases.0.exercises.0.reps" for s in out)


def test_authored_bracket_paths_are_canonicalised_before_admission_and_the_verifier_sees_registry_rows():
    def author(req, v):
        v = h.author(req, v)
        for s in v["statements"]:
            if s["claim_path"].startswith("phases."):
                parts = s["claim_path"].split(".")
                s["claim_path"] = f"plan.phases[{parts[1]}].exercises[{parts[3]}]"
        return v

    o, p = run(author=author)
    assert o.disposition == "PROCEED", (o.failure, o.findings[:2])
    paths = {s["claim_path"] for s in o.artifact["statements"]}
    assert not any("[" in path or path.startswith("plan.") for path in paths), paths
    assert any(s.get("authored_claim_path", "").startswith("plan.phases[") for s in o.artifact["statements"])
    verify_requests = [r for r in p.requests if r.generation_stage == "verify_complete_artifact"]
    assert verify_requests
    # The shared context travels in the user message (the system prefix stays cacheable).
    shared = str(verify_requests[0].user_message)
    assert "registry_candidates" in shared
    assert "BENCH-EX-" in shared
