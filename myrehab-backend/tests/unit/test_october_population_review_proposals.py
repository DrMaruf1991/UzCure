"""Replay the canonical RU/UZ failures as policy contracts, not live proof.

Candidate fb278692 removed the only exercise for NOT_APPLICABLE when the
verifier could not establish population/phase fit. The October candidate
requires explicit Doctor review of that mismatch, without inventing support.
"""
import pytest

from tests.bench import candidate_hooks
from tests.unit.test_october_policy_execution import run


@pytest.mark.parametrize("author_withholds", [False, True])
def test_unestablished_population_fit_retains_a_flagged_doctor_proposal(monkeypatch, author_withholds):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    path = "phases.0.exercises.0"

    def author(req, value):
        value = candidate_hooks.author(req, value)
        value["plan"]["phases"][0]["exercises"] = value["plan"]["phases"][0]["exercises"][:1]
        if author_withholds:
            exercise = value["plan"]["phases"][0]["exercises"][0]
            value["statements"] = [s for s in value["statements"] if s["claim_path"] != path]
            value["statements"].append({
                "claim_path": path, "text": "Population applicability needs Doctor review.",
                "provenance": {"channel": "REGISTRY", "registry_id": exercise["exercise_id"]},
                "support_state": "UNSUPPORTED", "missing_support": ["Population applicability"],
            })
        return value

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == path:
                row.update(verdict="NOT_APPLICABLE", repairable=True,
                           reason_codes=["REGISTRY_POPULATION_APPLICABILITY_NOT_ESTABLISHED"],
                           repair_instruction="Retain only as a clinician proposal pending applicability review.")
        return value

    outcome, _, _ = run(hooks={"author_grounded_rehabilitation_plan": author,
                              "verify_complete_artifact": verify})
    assert outcome.disposition == "PROCEED", outcome.findings
    assert outcome.physical_calls == 3 and not outcome.repair_used
    assert len(outcome.artifact["plan"]["phases"][0]["exercises"]) == 1
    proposal = outcome.artifact["doctor_review_proposals"][path]
    assert proposal["verified"] is False
    assert proposal["verdict"] == "NOT_APPLICABLE"
    assert outcome.artifact["requires_verification_findings_review"] is True
    assert path not in outcome.withheld_paths
    assert any(f.get("kind") == "clinical_proposal_awaiting_doctor" and path in f["paths"]
               for f in outcome.findings)


@pytest.mark.parametrize("hard_first", [False, True])
def test_soft_refusal_cannot_hide_an_invalid_registry_identity(monkeypatch, hard_first):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    path = "phases.0.exercises.0"

    def author(req, value):
        value = candidate_hooks.author(req, value)
        exercise = value["plan"]["phases"][0]["exercises"][0]
        value["statements"] = [s for s in value["statements"] if s["claim_path"] != path]
        soft = {"claim_path": path, "text": "Population fit requires review.",
                "provenance": {"channel": "REGISTRY", "registry_id": exercise["exercise_id"]},
                "support_state": "UNSUPPORTED", "missing_support": ["Population applicability"]}
        hard = {**soft, "provenance": {"channel": "REGISTRY", "registry_id": "invented-registry-id"}}
        value["statements"].extend([hard, soft] if hard_first else [soft, hard])
        return value

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == path:
                row.update(verdict="NOT_APPLICABLE", reason_codes=["POPULATION_FIT_UNESTABLISHED"], repairable=False)
        return value

    outcome, _, _ = run(hooks={"author_grounded_rehabilitation_plan": author,
                              "verify_complete_artifact": verify})
    assert path in outcome.withheld_paths
    proposals = (outcome.artifact or {}).get("doctor_review_proposals", {})
    assert not any(row.get("original_path", key) == path for key, row in proposals.items())


@pytest.mark.parametrize("hard_first", [False, True])
def test_soft_verdict_cannot_override_a_contradiction(monkeypatch, hard_first):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    path = "phases.0.exercises.0"

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        source = next(row for row in value["verdicts"] if row["claim_path"] == path)
        value["verdicts"] = [row for row in value["verdicts"] if row["claim_path"] != path]
        soft = {**source, "verdict": "NOT_APPLICABLE", "reason_codes": ["POPULATION_FIT_UNESTABLISHED"], "repairable": False}
        hard = {**source, "verdict": "CONTRADICTED", "reason_codes": ["CONTRADICTED"], "repairable": False}
        value["verdicts"].extend([hard, soft] if hard_first else [soft, hard])
        return value

    outcome, _, _ = run(hooks={"verify_complete_artifact": verify})
    assert path in outcome.withheld_paths
    proposals = (outcome.artifact or {}).get("doctor_review_proposals", {})
    assert not any(row.get("original_path", key) == path for key, row in proposals.items())

