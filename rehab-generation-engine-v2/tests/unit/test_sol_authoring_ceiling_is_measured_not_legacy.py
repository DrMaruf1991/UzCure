"""The Sol authoring output ceiling comes from measured reasoning, not the legacy 65%.

Reproduced on staging 2026-09-29 (multi-clinic run, job 40bb1b8b): the author
call declared 21,954 visible tokens; the legacy 65% reasoning fallback made
the ceiling 21,954 / 0.35 = 62,726, and the call spent exactly 62,726 output
tokens in 264 s without emitting the plan (outcome truncated). The retry took
31 s. Completed Sol authoring calls never used more than 36.9% reasoning or
19,979 output tokens.
"""

import pytest

from app.features.plan_generation.application.context_estimator import (
    limits_for,
    output_ceiling_for,
    reasoning_share_for,
)

STAGE = "author_grounded_rehabilitation_plan"


@pytest.mark.parametrize("model", ["gpt-6-sol", "gpt-5.6-sol"])
def test_the_runaway_window_is_closed(model):
    ceiling = output_ceiling_for(21954, STAGE, model, wire_cap=limits_for(model).max_output)
    assert ceiling < 62726
    assert ceiling == min(-(-21954 * 100 // 60), limits_for(model).max_output)


def test_the_measured_largest_sol_output_still_fits_with_margin():
    assert output_ceiling_for(12000, STAGE, "gpt-6-sol", wire_cap=65536) >= 19979


def test_other_models_and_stages_keep_their_profiles():
    assert reasoning_share_for(STAGE, "gpt-5.6-terra", "high") == 0.65
    assert reasoning_share_for("verify_complete_artifact", "gpt-6-sol", "high") == 0.65
    assert reasoning_share_for("assess_patient_context", "gpt-5.6-luna", "low") == 0.30
