"""Identical translated requirements do not acquire each other's verification state."""
from __future__ import annotations

from copy import deepcopy

import pytest

from app.features.plan_generation.application.plan_presentations import derive_review_presentations, project_review

A = "First supplied requirement."
B = "Second supplied requirement."
UNAVAILABLE = "A requirement with no supplied translation."
TRANSLATIONS = {"ru": "Подтвердите это требование.", "uz": "Mazkur talabni tasdiqlang.",
                "uz-cyrl": "Мазкур талабни тасдиқланг."}


def _review():
    # Deliberately identical target strings test identity; these are not clinical fidelity evidence.
    pairs = {A: dict(TRANSLATIONS), B: dict(TRANSLATIONS)}
    fidelity = {A: {"ru": True, "uz": False, "uz-cyrl": True},
                B: {language: True for language in TRANSLATIONS}}
    review = derive_review_presentations([], pairs, fidelity, requirements=[A, B])
    assert review["languages"]["uz"]["state"] == "READY"
    assert list(review["languages"]["uz"]["held_paths"]) == ["requirement.0"]
    return review


def _result(clarification):
    return {"__meta": {"artifact": {"doctor_review_proposals": {
        "phases.0.exercises.0": {"authored_constraints": [{
            "missing_support": ["", UNAVAILABLE, A, B, A],
            "clarification_request": clarification,
        }]},
    }}}}


@pytest.mark.parametrize("clarification", [A, B])
def test_held_requirement_ids_follow_each_actual_output_occurrence(clarification):
    result = project_review(_result(clarification), _review(), "uz")
    constraint = result["__meta"]["artifact"]["doctor_review_proposals"]["phases.0.exercises.0"]["authored_constraints"][0]
    assert constraint["missing_support"] == [TRANSLATIONS["uz"]] * 3
    assert constraint["clarification_request"] == TRANSLATIONS["uz"]
    expected = {"missing_support.0": "requirement.0", "missing_support.2": "requirement.0"}
    if clarification == A:
        expected["clarification_request"] = "requirement.0"
    assert constraint["presentation_held_paths"] == expected
    assert "missing_support.1" not in constraint["presentation_held_paths"]


def test_a_confirmed_locale_never_retains_another_locales_held_metadata():
    result = _result(B)
    constraint = result["__meta"]["artifact"]["doctor_review_proposals"]["phases.0.exercises.0"]["authored_constraints"][0]
    constraint["presentation_held_paths"] = {"missing_support.0": "requirement.0"}
    projected = project_review(deepcopy(result), _review(), "ru")
    actual = projected["__meta"]["artifact"]["doctor_review_proposals"]["phases.0.exercises.0"]["authored_constraints"][0]
    assert actual["missing_support"] == [TRANSLATIONS["ru"]] * 3
    assert "presentation_held_paths" not in actual
