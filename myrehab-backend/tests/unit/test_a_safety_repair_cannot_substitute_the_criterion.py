"""A bounded repair may reword a safety leaf; it may not replace the criterion.

Staging, 72 h to 2026-09-29: 133 safety REPLACEs, median 0.54 of the original
length, 15 dropped every number. Job 3f9cee6b: "SpO2 < 88% during walking"
came back as "dizziness during walking", re-bound to a registry precaution, and
the recheck verified the substitute. Job a3a050ba: cauda-equina stop criteria
were replaced by range-of-motion advice. A substitution is withheld instead,
and the author's own wording is kept for the doctor, marked unverified.
"""

from __future__ import annotations

from app.features.plan_generation.application import candidate_pipeline as cp


FACT = {"channel": "PATIENT_FACT", "patient_fact_id": "f3"}
REGISTRY = {"channel": "REGISTRY", "registry_id": "PULM_COPD_WALK_ENDURANCE_001"}


def test_rebinding_a_safety_leaf_to_another_source_is_a_substitution():
    assert (
        cp.safety_replacement_narrows(FACT, REGISTRY, "Stop if SpO2 < 88% during walking", "Stop if dizzy")
        == "SAFETY_REPAIR_CHANGED_BINDING"
    )


def test_dropping_every_threshold_is_a_substitution_even_on_the_same_binding():
    assert (
        cp.safety_replacement_narrows(FACT, FACT, "Stop if SpO2 < 88% or HR > 120", "Stop if short of breath")
        == "SAFETY_REPAIR_DROPPED_THRESHOLDS"
    )


def test_rewording_on_the_same_binding_is_a_repair():
    assert cp.safety_replacement_narrows(FACT, FACT, "Stop if SpO2 < 88%", "Stop walking if SpO2 falls below 88%") is None


def test_binding_an_unbound_leaf_is_a_repair():
    assert cp.safety_replacement_narrows({}, REGISTRY, "Stop on new calf pain", "Stop on new calf pain and swelling") is None


def test_only_safety_paths_are_guarded():
    assert cp.is_safety_leaf("safety_alerts.0")
    assert cp.is_safety_leaf("safety_alerts")
    # The plan-level stop criteria and emergency action were retired on 2026-10-01.
    assert not cp.is_safety_leaf("emergency_stop_criteria.2")
    assert not cp.is_safety_leaf("emergency_action")
    assert not cp.is_safety_leaf("phases.0.exercises.1")
    assert not cp.is_safety_leaf("goals.0")


def _pipeline() -> cp.CandidatePipeline:
    return cp.CandidatePipeline.__new__(cp.CandidatePipeline)


def test_apply_patches_withholds_a_safety_substitution_and_names_why(monkeypatch):
    # The whole-plan schema and source checks are covered elsewhere; this
    # isolates the safety guard that runs after them.
    def _replace(plan, path, value_json, **_):
        import json

        updated = json.loads(json.dumps(plan))
        updated["safety_alerts"][0] = json.loads(value_json)
        return updated

    monkeypatch.setattr(cp, "replacement_plan", _replace)
    monkeypatch.setattr(cp, "body_source_violations", lambda *a, **k: [])
    statements = [
        {
            "claim_path": "statements.s1",
            "text": "Stop if SpO2 < 88% during walking",
            "provenance": dict(FACT),
        }
    ]
    patches = [
        {
            "claim_path": "statements.s1",
            "action": "REPLACE",
            "text": "Stop if dizzy during walking",
            "plan_value_json": '{"alert": "Stop if dizzy during walking", "detail": "Rest and report it."}',
            "provenance": dict(REGISTRY),
        }
    ]
    statements[0]["claim_path"] = "safety_alerts.0"
    patches[0]["claim_path"] = "safety_alerts.0"
    plan = {"safety_alerts": [{"alert": "Stop if SpO2 < 88% during walking", "detail": "Rest and report it."}]}
    narrowed: dict[str, str] = {}
    candidates = [type("R", (), {"exercise_id": "PULM_COPD_WALK_ENDURANCE_001"})()]
    _, repaired, dropped = _pipeline()._apply_patches(
        statements,
        patches,
        [],
        rejected=["safety_alerts.0"],
        candidates=candidates,
        patient_fact_ids={"f3"},
        plan=plan,
        narrowed=narrowed,
    )
    assert repaired == []
    assert dropped == ["safety_alerts.0"]
    assert narrowed == {"safety_alerts.0": "SAFETY_REPAIR_CHANGED_BINDING"}


def test_the_same_patch_on_the_same_binding_is_applied(monkeypatch):
    def _replace(plan, path, value_json, **_):
        import json

        updated = json.loads(json.dumps(plan))
        updated["safety_alerts"][0] = json.loads(value_json)
        return updated

    monkeypatch.setattr(cp, "replacement_plan", _replace)
    monkeypatch.setattr(cp, "body_source_violations", lambda *a, **k: [])
    statements = [{"claim_path": "safety_alerts.0", "text": "x", "provenance": dict(FACT)}]
    patches = [
        {
            "claim_path": "safety_alerts.0",
            "action": "REPLACE",
            "text": "Stop walking if SpO2 falls below 88%",
            "plan_value_json": '{"alert": "Stop walking if SpO2 falls below 88%", "detail": "Rest and report it."}',
            "provenance": dict(FACT),
        }
    ]
    plan = {"safety_alerts": [{"alert": "Stop if SpO2 < 88% during walking", "detail": "Rest and report it."}]}
    narrowed: dict[str, str] = {}
    _, repaired, dropped = _pipeline()._apply_patches(
        statements, patches, [], rejected=["safety_alerts.0"], candidates=[],
        patient_fact_ids={"f3"}, plan=plan, narrowed=narrowed,
    )
    assert repaired == ["safety_alerts.0"] and dropped == [] and narrowed == {}
