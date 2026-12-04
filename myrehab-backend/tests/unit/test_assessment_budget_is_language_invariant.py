"""The assessment's output allowance does not scale with the script (measured).

Staging ledger 2026-09-29, 198 completed Luna assessments: largest total output
en 11,318, uz 10,073, uz-cyrl 9,189, ru 8,185. The language ratio (x1.41-1.54)
only widened the window a runaway fills: all 7 truncated assessments spent their
whole ceiling (up to 63,355 tokens; 74 s on job a23c2c3f) before a 10 s retry.
"""

import pytest

from app.features.plan_generation.application.candidate_budget import budget_for
from app.features.plan_generation.application.context_estimator import limits_for, output_ceiling_for

LARGEST_COMPLETED = 11318


def _budget(language):
    from dataclasses import MISSING, fields

    from app.features.plan_generation.application.candidate_budget import CaseSignal

    signal = CaseSignal(**{f.name: f.default for f in fields(CaseSignal) if f.default is not MISSING})
    return budget_for("assess_patient_context", signal, language=language)


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-cyrl"])
def test_every_language_gets_the_same_assessment_allowance(language):
    assert _budget(language).max_output_tokens == _budget("en").max_output_tokens


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-cyrl"])
def test_the_wire_ceiling_still_clears_the_largest_completed_assessment(language):
    visible = _budget(language).max_output_tokens
    ceiling = output_ceiling_for(visible, "assess_patient_context", "gpt-5.6-luna",
                                 wire_cap=limits_for("gpt-5.6-luna").max_output, reasoning_effort="low")
    assert ceiling >= 1.5 * LARGEST_COMPLETED
    assert ceiling < 25136  # the window job a23c2c3f's runaway filled
