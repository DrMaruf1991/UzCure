"""A VERIFY-refused typed leaf is withheld for the doctor, never repaired (owner, 2026-10-09).

Was: one bounded typed leaf repair must be schema-valid and independently
verified. Exactly three paid calls: no repair is bought, whatever the verifier
marks repairable. The refused leaf alone is withheld and disclosed (its emptied
phase is the doctor's to complete, ledger HX L-06), the gate record says why,
and every other verified leaf is delivered exactly as authored.
"""
import copy
import json

from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run

CONTRACT_REASON = "Exactly three paid calls: rejected claims are withheld for the doctor, never repaired."


def test_a_refused_typed_leaf_is_withheld_and_every_other_leaf_is_delivered_untouched(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    original = None
    verified_plans = []

    def author(req, value):
        nonlocal original
        result = candidate_hooks.author(req, value)
        original = copy.deepcopy(result["plan"])
        return result

    def verify(req, value):
        verified_plans.append(json.loads(req.user_message)["shared_context"]["plan"])
        result = candidate_hooks.verify(req, value)
        for row in result["verdicts"]:
            if row["claim_path"] == "phases.0.exercises.0":
                row.update(verdict="REGISTRY_MISMATCH", repairable=True, reason_codes=["fixture_dose_mismatch"])
        return result

    outcome, provider = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author,
                             "verify_complete_artifact": verify})
    assert [c.stage for c in provider.calls] == [
        "assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"]
    assert len(verified_plans) == 1 and len(outcome.logical_stages) == 3
    assert not outcome.repair_used and outcome.repaired_paths == []
    [gate] = [g for g in outcome.gates if g.get("gate") == "repair"]
    assert (gate["decision"], gate["reason"]) == ("skipped", CONTRACT_REASON)
    assert outcome.disposition == "PROCEED"
    delivered = outcome.artifact["plan"]
    assert delivered["phases"][0]["exercises"] == []
    assert "phases.0.exercises.0" in outcome.withheld_paths
    assert any(f.get("kind") == "phase_exercises_awaiting_doctor" for f in outcome.findings)
    # EVERY OTHER LEAF IS UNTOUCHED: the withholding removed one leaf and changed
    # nothing else. Compared field by field: the delivered plan is API-shaped
    # (`exercise_id` stripped, the registry name rebound deterministically).
    # The server owns the review fields (the decision becomes "caution" because
    # something was withheld, and the action labels are its own); every
    # authored section is delivered as written.
    server_owned = {"phases", "actions", "decision", "verdict"}
    # Each delivered row carries the server's row identity (domain/plan_rows, root 4.1), never authored.
    from app.features.plan_generation.domain.plan_rows import without_row_identity

    differing = sorted(key for key in original
                       if key not in server_owned and without_row_identity(delivered.get(key)) != original[key])
    assert differing == [], [(k, original.get(k), delivered.get(k)) for k in differing]
    phase_fields = {k: v for k, v in original["phases"][0].items() if k != "exercises"}
    assert {k: delivered["phases"][0].get(k) for k in phase_fields} == phase_fields
