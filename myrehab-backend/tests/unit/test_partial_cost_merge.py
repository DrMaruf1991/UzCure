import pytest

from app.features.plan_generation.infrastructure.job_repo import _merge_stage_usage


@pytest.mark.parametrize(
    "earlier,later", [(True, False), (False, True), (True, True), (False, False)]
)
def test_partial_cost_status_cannot_be_erased_by_a_later_attempt(earlier, later):
    merged = _merge_stage_usage(
        {
            "verification": {
                "cost_is_partial": earlier,
                "physical_calls": 2,
                "unknown_usage_calls": int(earlier),
                "estimated_cost_usd": 0.1,
            }
        },
        {
            "verification": {
                "cost_is_partial": later,
                "physical_calls": 1,
                "unknown_usage_calls": int(later),
                "estimated_cost_usd": 0.2,
            }
        },
    )
    assert merged["verification"] == {
        "cost_is_partial": earlier or later,
        "physical_calls": 3,
        "unknown_usage_calls": int(earlier) + int(later),
        "estimated_cost_usd": 0.3,
    }


def test_legacy_stage_without_a_flag_keeps_a_new_unknown_cost_warning():
    merged = _merge_stage_usage(
        {"verification": {"estimated_cost_usd": 0.1}},
        {"verification": {"cost_is_partial": True, "estimated_cost_usd": 0.2}},
    )
    assert merged["verification"]["cost_is_partial"] is True
