"""One bounded typed leaf repair must be schema-valid and independently verified."""
import copy
import json

import pytest

from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run


@pytest.mark.parametrize("fault", [None, "numeric_prose", "invented_source", "accepted_path", "duplicate", "recheck_rejected"])
def test_typed_leaf_repair_preserves_other_content_and_all_independent_gates(fault, monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    original = None
    verified_plans = []
    def author(req, value):
        nonlocal original
        result = candidate_hooks.author(req, value)
        original = copy.deepcopy(result["plan"])
        return result
    def verify(req, value):
        payload = json.loads(req.user_message)
        verified_plans.append(payload["shared_context"]["plan"])
        result = candidate_hooks.verify(req, value)
        for row in result["verdicts"]:
            if row["claim_path"] == "phases.0.exercises.0" and (len(verified_plans) == 1 or fault == "recheck_rejected"):
                row.update(verdict="REGISTRY_MISMATCH", repairable=True, reason_codes=["fixture_dose_mismatch"])
        return result
    def repair(req, value):
        payload = json.loads(req.user_message)
        patched = copy.deepcopy(payload["plan"]["phases"][0]["exercises"][0])
        patched["rest_seconds"] = "less than 60" if fault == "numeric_prose" else 60
        if fault == "invented_source":
            patched["evidence_pmids"] = ["99999999"]
        path = "plan_metadata.diagnosis_short" if fault == "accepted_path" else "phases.0.exercises.0"
        result = candidate_hooks.repair(req, value)
        result["patches"] = [{"claim_path": path, "action": "REPLACE", "plan_value_json": json.dumps(patched),
            "preserved_reason_codes": ["fixture_dose_mismatch"],
            "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": "case_history"}}]
        if fault == "duplicate":
            result["patches"].append(copy.deepcopy(result["patches"][0]))
        return result
    outcome, provider = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author,
                             "verify_complete_artifact": verify, "repair_rejected_artifact_paths": repair})
    assert sum(c.tool_name == "repair_rejected_artifact_paths" for c in provider.calls) == 1
    assert len(outcome.logical_stages) == 3
    if fault:
        # C4: the unrepaired leaf is withheld, which empties its phase; a plan
        # left incomplete by withholding is technical, not a clinical hold.
        assert outcome.disposition == "TECHNICAL_FAILURE" and outcome.artifact is None
    else:
        assert outcome.disposition == "PROCEED"
        assert len(verified_plans) == 2
        assert verified_plans[1]["phases"][0]["exercises"][0]["rest_seconds"] == 60
        delivered = outcome.artifact["plan"]
        assert delivered["phases"][0]["exercises"][0]["rest_seconds"] == 60
        # EVERY OTHER LEAF IS UNTOUCHED. Compared field by field rather than
        # whole-object, because the delivered plan is API-shaped — `exercise_id`
        # is stripped and `ai_suggested` / `evidence_level` / `evidence_source`
        # are added downstream — so a whole-object equality would be asserting
        # the shaping, not the repair.
        for phase_index, phase in enumerate(original["phases"]):
            for ex_index, exercise in enumerate(phase["exercises"]):
                if (phase_index, ex_index) == (0, 0):
                    continue
                after = delivered["phases"][phase_index]["exercises"][ex_index]
                for field, value in exercise.items():
                    if field in {"exercise_id", "name"}:
                        continue
                    assert after.get(field) == value, f"{phase_index}.{ex_index}.{field}"
        # `name` is excluded because a DETERMINISTIC step owns it: the canonical
        # registry name replaces the model's wording (`registry_names_rebound`),
        # which is not the repair and is asserted elsewhere.
        first = original["phases"][0]["exercises"][0]
        after_first = delivered["phases"][0]["exercises"][0]
        for field, value in first.items():
            if field in {"rest_seconds", "exercise_id", "name"}:
                continue
            assert after_first.get(field) == value, f"the repair also changed {field}"
        assert "phases.0.exercises.0" in outcome.repaired_paths
        assert any(g.get("gate") == "recheck" and g.get("decision") == "independently_verified"
                   for g in outcome.gates), outcome.gates
