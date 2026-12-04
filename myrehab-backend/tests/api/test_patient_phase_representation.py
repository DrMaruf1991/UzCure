"""Legacy accepted numeric representations retain exact approved identity."""

from copy import deepcopy

import pytest

from app.api.endpoints.plans import _approved_exercise_extensions
from tests.api.test_patient_exercise_projection_identity import _subject


@pytest.mark.parametrize("value", ["7", " 7 ", "7.0", 7.0])
def test_legacy_integral_phase_representation_preserves_exact_prescription(value):
    plan, row, raw = _subject()
    expected = _approved_exercise_extensions(plan, row, raw)
    raw["phases"][1]["phase_number"] = value
    assert _approved_exercise_extensions(plan, row, raw) == expected


@pytest.mark.parametrize("value", [True, 0, -7, "7 weeks", "7.5", 7.5, None, "", [], {}])
def test_invalid_phase_identity_never_borrows_another_prescription(value):
    plan, row, raw = _subject()
    raw["phases"][1]["phase_number"] = value
    assert _approved_exercise_extensions(plan, row, raw) == {}


def test_equivalent_duplicate_phase_numbers_never_guess_one_matching_prescription():
    plan, row, raw = _subject()
    duplicate = deepcopy(raw["phases"][1])
    duplicate["phase_number"] = "7"
    duplicate["exercises"][1]["monitoring"] = "Ambiguous competing instruction"
    raw["phases"].append(duplicate)
    assert _approved_exercise_extensions(plan, row, raw) == {}
