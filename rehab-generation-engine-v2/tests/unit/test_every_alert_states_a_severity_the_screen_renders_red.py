"""Owner rule: an acute concern and a Block interaction are shown to the doctor in red.

MINIMUM SAFETY LAYER (owner, 2026-10-07, supersedes "every alert red" of
2026-10-05): "the doctor doesn't need so much exaggerated things"; red is for
a genuine acute concern. The plan's own safety alerts are its content ("none"),
a Caution interaction and a draft awaiting the doctor are attention (amber).

Measured (myrehab-frontend plan-safety-review.tsx:211-222 and :184): the screen
renders an acute concern red only when its currency is CURRENT_UNRESOLVED, and
an UNCERTAIN acute concern, a drug-interaction alert, a safety alert and a
generation draft awaiting the doctor amber - because the engine exposed no
severity and the screen inferred one from a single field. Every doctor-facing
read (api/routes.operator_free_result: the poll, /jobs/{id}/original and
/plans/{id}/full) now carries one uniform field on every alert record:

    alert_severity: "critical" (red) | "attention" (amber) | "none"
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.api.routes import operator_free_result


def _result(**overrides) -> dict:
    result = {
        "output_language": "en",
        "safety_alerts": [{"alert": "Stop if the knee swells", "detail": "New swelling ends the session."}],
        "drug_interactions": [
            {"title": "Warfarin + aspirin", "description": "bleeding", "severity": "Block"},
            {"title": "Statin", "description": "myalgia", "severity": "Caution"},
            {"title": "Paracetamol", "description": "none", "severity": "OK"},
        ],
        "escalation_reasons": [
            {"code": "generation_draft_awaiting_doctor", "count": 1},
            {"code": "acute_activation_review", "count": 1},
            {"code": "plan_self_check_failed", "count": 1},
        ],
        "__meta": {"artifact": {"safety_review": {
            "state": "DOCTOR_ATTENTION",
            "current_acute_status": "UNCERTAIN",
            "concerns": [
                {"rule_id": "a", "state": "UNCERTAIN", "currency": "UNCLEAR"},
                {"rule_id": "b", "state": "PRESENT", "currency": "CURRENT_UNRESOLVED"},
            ],
        }}},
    }
    result.update(overrides)
    return result


def test_a_safety_alert_is_the_plans_content_not_an_alarm():
    view = operator_free_result(_result())
    assert [row["alert_severity"] for row in view["safety_alerts"]] == ["none"]


def test_a_block_interaction_is_critical_caution_attention_and_ok_none():
    view = operator_free_result(_result())
    assert [row["alert_severity"] for row in view["drug_interactions"]] == ["critical", "attention", "none"]


def test_acute_uncertain_and_current_unresolved_are_both_critical():
    review = operator_free_result(_result())["__meta"]["artifact"]["safety_review"]
    assert review["alert_severity"] == "critical"
    assert [c["alert_severity"] for c in review["concerns"]] == ["critical", "critical"]


@pytest.mark.parametrize(
    ("state", "status", "concerns", "expected"),
    [
        ("ACUTE_ACTIVATION_REVIEW", "CURRENT_UNRESOLVED", [], "critical"),
        ("DOCTOR_ATTENTION", "UNCERTAIN", [], "critical"),
        ("DOCTOR_ATTENTION", "NONE", [], "attention"),
        ("NORMAL", "NONE", [], "none"),
    ],
)
def test_the_review_state_maps_to_one_severity(state, status, concerns, expected):
    meta = {"artifact": {"safety_review": {"state": state, "current_acute_status": status, "concerns": concerns}}}
    review = operator_free_result(_result(__meta=meta))["__meta"]["artifact"]["safety_review"]
    assert review["alert_severity"] == expected


def test_only_the_acute_review_is_a_critical_escalation():
    reasons = operator_free_result(_result())["escalation_reasons"]
    assert [r["alert_severity"] for r in reasons] == ["attention", "critical", "attention"]


def test_the_job_response_schema_keeps_the_field():
    from app.features.plan_generation.api.schemas import EscalationReason

    reason = EscalationReason.model_validate({"code": "generation_draft_awaiting_doctor", "alert_severity": "critical"})
    assert reason.model_dump()["alert_severity"] == "critical"


def test_an_edit_never_stores_the_read_annotation():
    from app.features.plan_generation.application.alert_severity import strip_alert_severity

    view = operator_free_result(_result())
    stripped = strip_alert_severity(view)
    assert "alert_severity" not in str(stripped.get("safety_alerts"))
    assert "alert_severity" not in str(stripped.get("drug_interactions"))
    assert "alert_severity" not in str(stripped.get("escalation_reasons"))
