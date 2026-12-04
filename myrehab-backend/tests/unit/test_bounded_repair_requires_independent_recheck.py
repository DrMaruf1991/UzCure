"""Changed clinical content must pass layer three before it can be retained."""
import json

import pytest

from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_repair_gate_does_not_hold_on_bookkeeping import _run, _echo_replace


@pytest.mark.parametrize("second_verdict", ["SUPPORTED", "CONTRADICTED", "omitted", "duplicate"])
def test_repair_is_rechecked_once_and_only_supported_changes_survive(monkeypatch, second_verdict):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    rounds = []

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        rounds.append(json.loads(req.user_message))
        row = next((r for r in value["verdicts"] if r["claim_path"] == "safety_alerts"), None)
        assert row is not None, "changed safety content must be in the independent scope"
        if len(rounds) == 1:
            row.update(verdict="UNSUPPORTED", repairable=True,
                       repair_instruction="Reconcile the stop criterion with the case facts.")
        elif second_verdict == "omitted":
            value["verdicts"].remove(row)
        elif second_verdict == "duplicate":
            row.update(verdict="SUPPORTED", repairable=False)
            value["verdicts"].append(dict(row))
        else:
            row.update(verdict=second_verdict, repairable=False)
        return value

    provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS,
        "verify_complete_artifact": verify,
        "repair_rejected_artifact_paths": _echo_replace})
    outcome = _run(provider)
    assert len(rounds) == 2, (outcome.failure, outcome.gates, outcome.findings)
    assert len(outcome.logical_stages) == 3
    assert sum(c.operation == "repair_rejected_artifact_paths" for c in outcome.calls) == 1
    assert rounds[1]["shared_context"]["plan"], "full clinical context survives scope reduction"
    if second_verdict == "SUPPORTED":
        assert "safety_alerts" in outcome.repaired_paths
    else:
        assert "safety_alerts" not in outcome.repaired_paths
        assert "safety_alerts" in outcome.withheld_paths
        assert not outcome.artifact["plan"]["safety_alerts"]
