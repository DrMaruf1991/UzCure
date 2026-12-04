"""ROOT FIT-3: a need decided REGISTRY(X) silently ended with no exercise.

Staging (engine 61743d5, stroke job bdd24020): Call 2 decided the `transfers`
need REGISTRY(NEURO_BRAIN_TRANS_SIT_STAND_001). Verification withheld that
exercise (NEED_MISMATCH at phases.0.exercises.0) and another transfer row was
withheld as not offered for its need; the plan was delivered with no exercise
for `transfers`, `registry_targeting.gaps_withheld` did not list it, and no
finding named the unmet need. `validate_need_decisions` and
`need_binding_violations` (registry_orchestration.py:418-499) check each
exercise against the decisions, but nothing checked each decision against the
delivered body.

Invariant: every need decided REGISTRY(X) or PARTIAL_INTERNAL_FIT(X) is
delivered with X at a kept path, or is disclosed to the doctor as unmet.
"""

from __future__ import annotations

from app.features.plan_generation.application.pipeline.registry_orchestration import (
    REGISTRY_DECISION_NOT_DELIVERED,
    undelivered_registry_decisions,
    undelivered_registry_decision_findings,
)

PLAN = {"phases": [
    {"exercises": [
        {"exercise_id": "NEURO_BRAIN_TRANS_SIT_STAND_001", "need_id": "transfers", "name": "Sit to stand"},
        {"exercise_id": "NEURO_BRAIN_BAL_STAND_STATIC_001", "need_id": "standing", "name": "Static standing"},
    ]},
    {"exercises": [
        {"exercise_id": "CR_EXT_ASSIST_WALK_001", "need_id": "walking", "name": "Assisted walking"},
    ]},
]}
DECISIONS = {
    "transfers": {"need_id": "transfers", "decision": "REGISTRY", "registry_id": "NEURO_BRAIN_TRANS_SIT_STAND_001"},
    "standing": {"need_id": "standing", "decision": "REGISTRY", "registry_id": "NEURO_BRAIN_BAL_STAND_STATIC_001"},
    "walking": {"need_id": "walking", "decision": "PARTIAL_INTERNAL_FIT", "registry_id": "CR_EXT_ASSIST_WALK_001"},
    "speech": {"need_id": "speech", "decision": "NO_INTERNAL_FIT", "registry_id": None},
}


def test_a_registry_decision_whose_exercise_was_withheld_is_named():
    withheld = {"phases.0.exercises.0"}  # the verifier's NEED_MISMATCH, as on staging
    assert undelivered_registry_decisions(PLAN, withheld, DECISIONS, disclosed=set()) == [
        {"need_id": "transfers", "registry_id": "NEURO_BRAIN_TRANS_SIT_STAND_001",
         "decision": "REGISTRY", "withheld_paths": ["phases.0.exercises.0"]}]


def test_a_withheld_ancestor_withholds_the_exercise_and_a_field_does_not():
    assert [r["need_id"] for r in undelivered_registry_decisions(PLAN, {"phases.1"}, DECISIONS, set())] == ["walking"]
    assert undelivered_registry_decisions(PLAN, {"phases.1.exercises.0.notes"}, DECISIONS, set()) == []


def test_a_need_already_disclosed_is_not_named_twice():
    assert undelivered_registry_decisions(PLAN, {"phases.0.exercises.0"}, DECISIONS, {"transfers"}) == []


def test_a_decided_id_delivered_under_another_need_does_not_cover_the_decision():
    plan = {"phases": [{"exercises": [
        {"exercise_id": "NEURO_BRAIN_TRANS_SIT_STAND_001", "need_id": "standing"}]}]}
    rows = undelivered_registry_decisions(plan, set(), {"transfers": DECISIONS["transfers"]}, set())
    assert [r["need_id"] for r in rows] == ["transfers"]


def test_the_finding_is_a_doctor_decision_in_every_language():
    from app.features.plan_generation.application.candidate_runner import c4_findings
    from app.features.plan_generation.application.review_localization import finding_detail

    rows = undelivered_registry_decisions(PLAN, {"phases.0.exercises.0"}, DECISIONS, set())
    [finding] = undelivered_registry_decision_findings(rows, [{"need_id": "transfers", "query": "sit to stand transfer"}])
    assert finding["kind"] == REGISTRY_DECISION_NOT_DELIVERED and finding["outcome"] == "DOCTOR_ATTENTION"
    assert finding["paths"] == ["need_decisions.transfers"]
    assert finding["subjects"]["need_decisions.transfers"]["text"] == "sit to stand transfer"
    for language in ("en", "ru", "uz", "uz-cyrl"):
        assert finding_detail(finding, language), language
    assert [r.code for r in c4_findings([finding], "en")] == ["REGISTRY_DECISION_NOT_DELIVERED"]


def test_through_the_pipeline_a_verifier_withheld_decision_is_disclosed():
    """End to end (bench pipeline): the verifier refuses the REGISTRY exercise for NEED_MISMATCH."""
    from tests.unit.test_orchestrator_registry_first_end_to_end import _run

    outcome, _provider, _repo, state, _rows = _run("fit3", gap=False, mismatch=True)
    assert outcome.withheld_reasons.get("phases.0.exercises.0") == "registry:NEED_MISMATCH"
    decided = {r["need_id"]: r for r in outcome.registry_targeting["need_decisions"]}
    need = next(n for n, r in decided.items() if r["registry_id"] == state["offered"]["n-sts"][0])
    finding = next(f for f in outcome.findings if f.get("kind") == REGISTRY_DECISION_NOT_DELIVERED)
    assert finding["paths"] == [f"need_decisions.{need}"]
    assert {g["need_id"]: g["reason"] for g in outcome.registry_targeting["gaps_withheld"]}[need] == (
        "registry_decision_not_delivered")


from tests.unit.test_orchestrator_registry_first_end_to_end import _ledger_schema  # noqa: E402,F401 (fixture)
