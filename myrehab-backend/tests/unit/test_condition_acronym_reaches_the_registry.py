"""A multi-word condition also reaches registry rows that list its acronym.

Staging job f877d26c (severe TBI): layer 1 targeted "traumatic brain injury";
the 46 NEURO_BRAIN_* rows list `tbi`, so the pool held none of them.
"""
from app.features.plan_generation.infrastructure.exercise_repo import _expand_condition_keywords


def test_three_word_condition_adds_its_initials():
    assert _expand_condition_keywords(["traumatic brain injury"]) == ["traumatic brain injury", "tbi"]


def test_two_word_and_numeric_conditions_get_no_acronym():
    assert _expand_condition_keywords(["knee osteoarthritis"]) == ["knee osteoarthritis"]
    assert _expand_condition_keywords(["type 2 diabetes"]) == ["type 2 diabetes"]


def test_no_duplicate_acronyms():
    out = _expand_condition_keywords(["traumatic brain injury", "Traumatic brain injury."])
    assert out == ["traumatic brain injury", "tbi"]


def test_stopwords_do_not_form_acronyms():
    assert _expand_condition_keywords(["chronic kidney disease"]) == ["chronic kidney disease"]
