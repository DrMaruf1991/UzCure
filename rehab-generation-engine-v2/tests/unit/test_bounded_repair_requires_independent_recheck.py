"""Changed clinical content must pass layer three before it can be retained.

Under the three-call contract (owner, 2026-10-09) nothing changes clinical
content after layer three: no repair and no recheck exist. So a claim layer
three rejected is never retained in any form - neither as authored nor as a
"correction" - it is withheld for the doctor, and the run proceeds on what
layer three accepted.
"""
import json

from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_repair_gate_does_not_hold_on_bookkeeping import _run


def test_a_rejected_safety_claim_is_withheld_and_never_changed(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    rounds = []

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        rounds.append(json.loads(req.user_message))
        row = next((r for r in value["verdicts"] if r["claim_path"] == "safety_alerts"), None)
        assert row is not None, "the safety content is in the independent scope"
        row.update(verdict="UNSUPPORTED", repairable=True,
                   repair_instruction="Reconcile the stop criterion with the case facts.")
        return value

    provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, "verify_complete_artifact": verify})
    outcome = _run(provider)
    assert len(rounds) == 1, (outcome.failure, outcome.gates, outcome.findings)
    assert rounds[0]["shared_context"]["plan"], "full clinical context reaches the one verification"
    assert len(outcome.logical_stages) == 3
    assert not any(c.operation == "repair_rejected_artifact_paths" for c in outcome.calls)
    assert "safety_alerts" not in outcome.repaired_paths
    assert "safety_alerts" in outcome.withheld_paths
    assert not outcome.artifact["plan"]["safety_alerts"]
