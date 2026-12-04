"""A refused sentence costs the sentence, not the section.

Runtime audit of 2026-09-06: seven held runs across production and staging
carry `"the plan is incomplete once refused content is removed:
plan.safety_alerts is empty; the section is required"`. Production job
8d90dce7 is the clean proof — its recheck gate reads `{"decision": "proceed",
"withheld_after_repair": ["safety_alerts"]}` and the run was held immediately
afterwards. The verifier's own request had been sentence-level: keep the
cardiac, fall-risk and knee-limit alerts, remove or source the
dual-antiplatelet assertion.

The cause was granularity: a whole clinical list was one leaf, so withholding
the answer removed every item, and `safety_alerts` is a section a plan must
have. Withholding — which exists so a plan can be delivered without an
unsupported sentence — emptied the plan instead.

A clinical list is now one leaf per item. These tests hold that, and hold the
line that a section every item of which is refused still stops the run: that is
the case the required-section rule is for.
"""

from __future__ import annotations

from app.features.plan_generation.application.candidate_pipeline import (
    consequential_plan_leaves,
    prune_plan,
    with_plan_leaf_claims,
)

PLAN = {
    "phases": [
        {
            "phase_number": 1,
            "phase_name": "Protected motion",
            "exercises": [{"name": "Quadriceps setting", "sets": 3}],
        }
    ],
    "safety_alerts": [
        {"alert": "Stop for chest pain", "severity": "high"},
        {"alert": "Stop for a fall", "severity": "high"},
        {"alert": "Dual antiplatelet caution", "severity": "medium"},
    ],
    "reassessment": ["Recheck knee flexion at week 2", "Recheck gait speed at week 4"],
    "plan_metadata": {"diagnosis_short": "Right total knee arthroplasty, day 9"},
}


def test_each_alert_is_its_own_question():
    leaves = consequential_plan_leaves(PLAN)
    assert "safety_alerts.0" in leaves
    assert "safety_alerts.2" in leaves
    assert "safety_alerts" not in leaves, "the whole list is no longer one answer"
    assert "plan_metadata.diagnosis_short" in leaves, "a scalar stays one leaf"


def test_a_single_item_section_stays_one_leaf():
    leaves = consequential_plan_leaves({**PLAN, "safety_alerts": [{"alert": "Only one"}]})
    assert "safety_alerts" in leaves
    assert "safety_alerts.0" not in leaves


def test_withholding_one_alert_keeps_the_others():
    pruned = prune_plan(PLAN, ["safety_alerts.2"])
    alerts = pruned["safety_alerts"]
    assert len(alerts) == 2
    assert all(a["alert"] != "Dual antiplatelet caution" for a in alerts)
    assert len(pruned["reassessment"]) == 2


def test_withholding_two_items_of_one_section_removes_exactly_those():
    pruned = prune_plan(PLAN, ["safety_alerts.0", "safety_alerts.2"])
    assert [a["alert"] for a in pruned["safety_alerts"]] == ["Stop for a fall"]


def test_withholding_every_item_still_empties_the_section():
    """The case the required-section rule is actually for."""
    pruned = prune_plan(PLAN, ["safety_alerts.0", "safety_alerts.1", "safety_alerts.2"])
    assert pruned["safety_alerts"] == []


def test_a_statement_about_the_section_supports_each_item():
    statements = [
        {
            "claim_path": "safety_alerts",
            "text": "The alerts follow the discharge summary.",
            "provenance": {"channel": "PATIENT_RECORD"},
            "support_state": "SUPPORTED",
        }
    ]
    claims = with_plan_leaf_claims(statements, PLAN)
    by_path = {str(c.get("claim_path")): c for c in claims if c.get("server_leaf")}
    for index in range(3):
        support = by_path[f"safety_alerts.{index}"]["support"]
        assert support, f"safety_alerts.{index} arrived with no support"
        assert "discharge summary" in support[0]["text"]
