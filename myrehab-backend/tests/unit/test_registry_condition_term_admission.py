"""Registry-owned condition phrases must survive the query boundary."""
from app.features.plan_generation.infrastructure.exercise_repo import _expand_condition_keywords


def test_registry_identifiers_and_equivalent_phrases_are_one_query():
    assert _expand_condition_keywords([
        "stroke_ischemic", "stroke ischemic", "stroke-ischemic", "  Stroke   Ischemic  ",
    ]) == ["stroke ischemic"]


def test_compound_registry_terms_keep_their_full_meaning():
    assert _expand_condition_keywords([
        "congenital_heart_disease", "post_icd", "type_2_diabetes", "covid-19",
    # "chd" is the three-word initials rule (5e170424); the registry lists no
    # such token, so it reaches no row, and the full phrase still does.
    ]) == ["congenital heart disease", "chd", "post icd", "type 2 diabetes", "covid 19"]


def test_query_normalization_does_not_admit_wildcard_or_punctuation_only_terms():
    assert _expand_condition_keywords(["%%%%", "____", "12345", "stroke%", "x'; DROP TABLE"]) == []


def test_combining_only_stopwords_does_not_create_a_registry_query():
    assert _expand_condition_keywords([
        "the patient", "with the", "from the", "stable patient", "rehabilitation program", "during therapy",
    ]) == []
