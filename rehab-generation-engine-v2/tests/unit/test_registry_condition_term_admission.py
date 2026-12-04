"""Registry-owned condition phrases must survive the query boundary."""
from app.features.plan_generation.infrastructure.exercise_repo import _expand_condition_keywords


def test_registry_identifiers_and_equivalent_phrases_are_one_query():
    assert _expand_condition_keywords([
        "stroke_ischemic", "stroke ischemic", "stroke-ischemic", "  Stroke   Ischemic  ",
    ]) == ["stroke ischemic"]


def test_compound_registry_terms_keep_their_full_meaning():
    assert _expand_condition_keywords([
        "congenital_heart_disease", "post_icd", "type_2_diabetes", "covid-19",
    # No initials without a registry that uses them as a token.
    ]) == ["congenital heart disease", "post icd", "type 2 diabetes", "covid 19"]


def test_query_normalization_does_not_admit_wildcard_or_punctuation_only_terms():
    assert _expand_condition_keywords(["%%%%", "____", "12345", "stroke%", "x'; DROP TABLE"]) == []


def test_words_no_registry_row_uses_do_not_create_a_registry_query():
    """Decided by the registry's own tokens, not a stopword list (owner rule:
    no clinical vocabulary in code)."""
    tokens = frozenset({"stroke", "ischemic", "stable", "angina", "program", "walking"})
    assert _expand_condition_keywords([
        "the patient", "with the", "from the", "stable patient", "rehabilitation program", "during therapy",
    ], registry_conditions=("stroke_ischemic", "stable_angina"), registry_tokens=tokens) == []
    assert _expand_condition_keywords(
        ["stable angina", "walking program"],
        registry_conditions=("stroke_ischemic", "stable_angina"), registry_tokens=tokens,
    ) == ["stable angina", "walking program"]
