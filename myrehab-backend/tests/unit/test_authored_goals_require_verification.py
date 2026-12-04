"""Goals added to the author schema enter ordinary clinical verification."""
import json

import pytest

from tests.bench import candidate_hooks
from tests.unit.test_october_policy_execution import run


@pytest.mark.parametrize("verdict", ["UNSUPPORTED", "CONTRADICTED"])
def test_unclaimed_authored_goal_is_independently_verified(monkeypatch, verdict):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    observed = []

    def author(req, value):
        value = candidate_hooks.author(req, value)
        value["plan"]["goals"] = [
            {"text": "Return to independent dressing.", "kind": "functional"},
            {"text": "Reassess documented walking assistance.", "kind": "outcome"},
        ]
        value["statements"] = [row for row in value["statements"] if not row["claim_path"].startswith("goals")]
        return value

    def verify(req, value):
        observed.append(json.loads(req.user_message))
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == "goals.0":
                row.update(verdict=verdict, reason_codes=[verdict], repairable=False)
        return value

    outcome, _, _ = run(hooks={"author_grounded_rehabilitation_plan": author,
                              "verify_complete_artifact": verify})
    assert outcome.disposition == "PROCEED", outcome.findings
    assert outcome.physical_calls == 3
    assert '"goals.0"' in json.dumps(observed)
    assert '"goals.1"' in json.dumps(observed)
    proposals = outcome.artifact["doctor_review_proposals"]
    if verdict == "UNSUPPORTED":
        assert proposals["goals.0"]["verified"] is False
        assert outcome.artifact["requires_verification_findings_review"] is True
    else:
        assert "goals.0" in outcome.withheld_paths
        assert len(outcome.artifact["plan"]["goals"]) == 1
        assert outcome.artifact["plan"]["goals"][0]["text"] == "Reassess documented walking assistance."
