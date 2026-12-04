"""Compact author references preserve the exact full verification question."""
from copy import deepcopy
import json

import pytest
from jsonschema import Draft202012Validator

from app.features.plan_generation.application import llm_functions as lf
from app.features.plan_generation.application.pipeline import claim_paths
from app.features.plan_generation.infrastructure.openai_provider import _to_openai_strict_schema
from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run


def _row(text=None, path="safety_alerts.0"):
    return {"claim_path": path, "text": text,
            "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": "fact-1"},
            "support_state": "UNSUPPORTED", "missing_support": ["Current assessment"],
            "clarification_request": "Confirm current status"}


def test_wire_accepts_exact_value_reference_without_duplicated_text():
    schema = _to_openai_strict_schema(lf.GROUNDED_REHAB_PLAN_SCHEMA)["properties"]["statements"]["items"]
    assert list(Draft202012Validator(schema).iter_errors(_row())) == []


def test_strict_provenance_does_not_force_unrelated_null_source_fields():
    schema = _to_openai_strict_schema(lf.GROUNDED_REHAB_PLAN_SCHEMA)["properties"]["statements"]["items"]["properties"]["provenance"]
    assert list(Draft202012Validator(schema).iter_errors(_row()["provenance"])) == []


def test_materialization_is_lossless_for_verifier_and_constraints():
    plan = {"safety_alerts": ["Use the documented assistance for this task."]}
    compact = [_row()]
    explicit = [_row(plan["safety_alerts"][0])]
    before = deepcopy(compact)
    restored = claim_paths.materialize_author_statement_references(compact, plan)
    assert restored == explicit
    assert compact == before
    assert claim_paths.with_plan_leaf_claims(restored, plan) == claim_paths.with_plan_leaf_claims(explicit, plan)
    assert len(json.dumps(compact)) < len(json.dumps(explicit))


@pytest.mark.parametrize("path", ["statements.0", "safety_alerts.9", "safety_alerts.-1", "phases", "plan.safety_alerts[0]"])
def test_invalid_or_noncanonical_reference_is_not_invented(path):
    with pytest.raises(ValueError, match="author_statement_reference"):
        claim_paths.materialize_author_statement_references([_row(path=path)], {"safety_alerts": ["text"]})


def test_object_reference_retains_every_clinical_value_and_explicit_rationale():
    exercise = {"exercise_id": "REG_1", "sets": 2, "reps": 4, "laterality": "left", "notes": "Only after clearance"}
    plan = {"phases": [{"exercises": [exercise]}]}
    explicit = _row("Independent rationale remains explicit", "statements.0")
    rows = claim_paths.materialize_author_statement_references([_row(path="phases.0.exercises.0"), explicit], plan)
    assert json.loads(rows[0]["text"]) == exercise
    assert rows[1] == explicit


def test_full_pipeline_resolves_reference_before_verification(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    seen = []
    expected = []
    def author(req, value):
        result = candidate_hooks.author(req, value)
        expected.append(dict(result["plan"]["safety_alerts"][0]))  # as authored, before the server stamps its row id
        result["statements"].append({**_row(), "support_state": "SUPPORTED",
            "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": json.loads(req.user_message)["accepted_facts"][0]["fact_id"]}})
        return result
    def verify(req, value):
        seen.extend(json.loads(req.user_message)["claims"])
        return candidate_hooks.verify(req, value)
    outcome, _ = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author, "verify_complete_artifact": verify})
    assert outcome.disposition == "PROCEED", outcome.findings
    claim = next(c for c in seen if c["claim_path"] == "safety_alerts.0")
    # This fixture authors an alert object, not a prose string. Decode the
    # verifier's actual assertion and compare every field, not just a label.
    assert json.loads(claim["text"]) == expected[0]
    assert claim["missing_support"] == ["Current assessment"]
    assert claim["clarification_request"] == "Confirm current status"


def test_legacy_unused_null_provenance_is_read_without_changing_real_citations():
    row = _row("Explicit assertion")
    row["provenance"].update(registry_id=None, evidence_id=None, pmid=None)
    raw = {"statements": [row]}
    before = deepcopy(raw)
    restored = lf.current_author_answer(raw)
    assert restored["statements"][0] == _row("Explicit assertion")
    assert raw == before


def test_nonempty_cross_channel_citation_is_not_silently_erased():
    row = _row("Explicit assertion")
    row["provenance"]["registry_id"] = "other-source"
    restored = lf.current_author_answer({"statements": [row]})
    assert restored["statements"][0]["provenance"]["registry_id"] == "other-source"


def test_a_bad_reference_is_one_withheld_statement_not_a_stopped_run(monkeypatch):
    """Was: stops before any verifier call. A null-text reference to a path the plan
    does not hold is a wire-valid answer (the wire cannot name the plan's paths);
    contract conformance (2026-10-12) found it stopped the whole run as
    missing_required_fields. It is the author's item: withheld on its own, with its
    reason, and never sent to the verifier as a claim; the rest of the plan goes on."""
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    def author(req, value):
        result = candidate_hooks.author(req, value)
        result["statements"].append(_row(path="safety_alerts.999"))
        return result
    outcome, provider = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author})
    assert outcome.disposition == "PROCEED", (outcome.failure, outcome.findings[-2:])
    assert outcome.withheld_reasons["safety_alerts.999"].startswith("admission:STATEMENT_REFERENCE_UNRESOLVED")
    assert any(call.stage == "verify_complete_artifact" for call in provider.calls)
    assert not any(v.get("claim_path") == "safety_alerts.999" for v in outcome.artifact.get("verdicts") or [])
