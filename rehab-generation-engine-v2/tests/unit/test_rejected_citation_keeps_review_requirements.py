"""Counterexample from nonacute UZ case 3: rejected citation must not erase a question."""
import json
import pytest
from tests.bench import candidate_hooks
from tests.unit.test_october_policy_execution import run

@pytest.mark.parametrize("provenance", [
    {"channel": "PATIENT_FACT"},
    {"channel": "PATIENT_FACT", "patient_fact_id": "not-in-accepted-facts"},
])
def test_rejected_citation_still_requires_doctor_resolution(monkeypatch, provenance):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    path = "phases.0.exercises.0"
    seen = {}
    question = "Confirm whether the prior instruction still applies and when its course began."
    def author(req, value):
        value = candidate_hooks.author(req, value)
        value["statements"] = [s for s in value["statements"] if s["claim_path"] != path]
        value["statements"].append({"claim_path": path, "text": "Original source records a prior instruction.",
            "provenance": provenance, "support_state": "UNSUPPORTED",
            "missing_support": ["Current status and course start are unknown."],
            "clarification_request": question})
        return value
    def verify(req, value):
        seen.update({r["claim_path"]: r for r in json.loads(req.user_message)["claims"]})
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == path:
                row.update(verdict="SUPPORTED", reason_codes=["ORIGINAL_SOURCE_MATCH"], repairable=False)
        return value
    outcome, _, _ = run(hooks={"author_grounded_rehabilitation_plan": author,
                              "verify_complete_artifact": verify})
    assert outcome.disposition == "PROCEED", outcome.findings
    assert outcome.physical_calls == 3 and not outcome.repair_used
    claim = seen[path]
    assert any(question == row.get("clarification_request") for row in claim.get("authored_constraints", [])), "Citation rejection silently erased the independent Doctor question"
    assert not any(row.get("provenance") == provenance for row in claim["support"])
    proposal = outcome.artifact["doctor_review_proposals"][path]
    assert proposal["verified"] is False
    assert any(question == row.get("clarification_request") for row in proposal["authored_constraints"])


@pytest.mark.parametrize("row_index", [0, 1])
def test_captured_nonacute_uz_medication_and_safety_constraints_survive(monkeypatch, row_index):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    from pathlib import Path
    fixture = json.loads((Path(__file__).parents[1] / "fixtures/nonacute_uz_rejected_constraints.json").read_text(encoding="utf-8"))
    row = fixture["rows"][row_index]
    section = row["path"].split(".")[0]
    path = row["path"]
    statement = {**row["statement"], "claim_path": path}
    seen = {}
    def author(req, value):
        value = candidate_hooks.author(req, value)
        value["plan"][section] = row["section_body"]
        value["statements"] = [s for s in value["statements"] if not s["claim_path"].startswith(section + ".")]
        value["statements"].append(statement)
        return value
    def verify(req, value):
        seen.update({r["claim_path"]: r for r in json.loads(req.user_message)["claims"]})
        value = candidate_hooks.verify(req, value)
        for verdict in value["verdicts"]:
            if verdict["claim_path"] == path or verdict["claim_path"].startswith(path + "."):
                verdict.update(verdict="SUPPORTED", reason_codes=["ORIGINAL_SOURCE_MATCH"], repairable=False)
        return value
    outcome, _, _ = run(hooks={"author_grounded_rehabilitation_plan": author, "verify_complete_artifact": verify})
    assert outcome.disposition == "PROCEED", outcome.failure
    assert outcome.physical_calls == 3
    relevant = {key: claim for key, claim in seen.items() if key == path or key.startswith(path + ".")}
    assert relevant, (list(seen), outcome.withheld_reasons, outcome.findings)
    for delivered_path, claim in relevant.items():
        assert claim["authored_constraints"][0]["clarification_request"] == statement["clarification_request"]
        assert not any(s.get("provenance") == statement["provenance"] for s in claim["support"])
        proposal = outcome.artifact["doctor_review_proposals"][delivered_path]
        assert proposal["verified"] is False
        assert proposal["authored_constraints"][0]["missing_support"] == statement["missing_support"]
        assert proposal["authored_constraints"][0]["clarification_request"] == statement["clarification_request"]
        assert any(f.get("kind") == "clinical_proposal_awaiting_doctor" and delivered_path in f.get("paths", []) for f in outcome.findings)


def test_retained_requirement_cannot_restore_contradicted_content(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    path = "phases.0.exercises.0"
    def author(req, value):
        value = candidate_hooks.author(req, value)
        value["statements"] = [s for s in value["statements"] if s["claim_path"] != path]
        value["statements"].append({"claim_path": path, "text": "Requires Doctor parameters.",
            "provenance": {"channel": "PATIENT_FACT"}, "support_state": "UNSUPPORTED",
            "clarification_request": "Confirm the parameters."})
        return value
    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == path:
                row.update(verdict="CONTRADICTED", reason_codes=["CONTRADICTED"], repairable=False)
        return value
    outcome, _, _ = run(hooks={"author_grounded_rehabilitation_plan": author, "verify_complete_artifact": verify})
    assert path in outcome.withheld_paths
    assert not any(p.get("original_path", key) == path for key, p in
        (outcome.artifact or {}).get("doctor_review_proposals", {}).items())
