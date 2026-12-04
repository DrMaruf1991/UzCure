from app.api.endpoints.adaptive_api import EvaluateRequest, evaluate_adaptive, get_thresholds


def test_adaptive_evaluation_does_not_invent_decision_or_prescription():
    result = evaluate_adaptive(
        EvaluateRequest(
            body_system="CARDIAC",
            daily_logs=[{"pain_score": 10, "compliance": False}],
            current_prescription={"sets": 3, "reps": 10},
        ),
        current_user=object(),
    )

    assert result["status"] == "clinician_policy_required"
    assert result["decision"] is None
    assert result["new_prescription"] is None
    assert result["clinical_alert"] is None


def test_adaptive_threshold_endpoint_does_not_publish_global_rules():
    result = get_thresholds("CARDIAC", current_user=object())

    assert result == {
        "body_system": "CARDIAC",
        "thresholds": None,
        "status": "clinician_policy_required",
    }
