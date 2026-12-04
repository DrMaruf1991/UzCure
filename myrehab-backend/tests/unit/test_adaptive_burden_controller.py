from app.services.adaptive_burden_controller import AdaptiveBurdenController


def test_clinical_and_engagement_values_do_not_invent_burden_rules():
    controller = AdaptiveBurdenController()

    assert (
        controller.compute_burden_level(
            {
                "last_pain_score": 10,
                "last_mood": "bad",
                "age": 90,
                "plan_day": 1,
                "learning_streak_days": 0,
                "total_articles_read": 0,
            }
        )
        == "reduced"
    )
    assert (
        controller.apply_population_adjustment("reduced", {"age": 90, "plan_day": 1})["adjustments"]
        == {}
    )


def test_only_clinician_approved_burden_and_adjustments_are_applied():
    controller = AdaptiveBurdenController()
    context = {
        "approved_content_burden_level": "minimal",
        "content_burden_clinician_approved": True,
        "approved_content_adjustments": {"max_articles_per_day": 1, "prefer_short": True},
    }

    assert controller.compute_burden_level(context) == "minimal"
    result = controller.apply_population_adjustment("minimal", context)
    assert result["max_articles_per_day"] == 1
    assert result["prefer_short"] is True


def test_unapproved_or_unknown_burden_fails_closed():
    controller = AdaptiveBurdenController()

    assert controller.compute_burden_level({"approved_content_burden_level": "full"}) == "reduced"
    assert (
        controller.compute_burden_level(
            {
                "approved_content_burden_level": "invented",
                "content_burden_clinician_approved": True,
            }
        )
        == "reduced"
    )
