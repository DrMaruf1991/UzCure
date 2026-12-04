"""A multi-word condition also reaches registry rows that list its acronym.

Staging job f877d26c (severe TBI): layer 1 targeted "traumatic brain injury";
the 46 NEURO_BRAIN_* rows list `tbi`, so the pool held none of them.

The initials are admitted only when the registry itself uses them as a token.
A curated stopword list used to decide which words formed initials ("chronic"
was excluded, so "chronic kidney disease" never reached rows keyed `ckd`) and
produced initials no row uses (pfl, sgs, fdp, fmd, pcv in the four live jobs of
2026-10-04, each an empty target).
"""
from app.features.plan_generation.infrastructure.exercise_repo import _expand_condition_keywords

TOKENS = frozenset({"tbi", "ckd", "traumatic", "brain", "injury", "chronic", "kidney", "disease",
                    "knee", "osteoarthritis", "type", "2", "diabetes", "post", "fusion", "late"})
CONDITIONS = ("tbi", "ckd", "knee_osteoarthritis", "type_2_diabetes", "post_fusion_late")


def expand(terms):
    return _expand_condition_keywords(terms, registry_conditions=CONDITIONS, registry_tokens=TOKENS)


def test_three_word_condition_adds_its_initials():
    assert expand(["traumatic brain injury"]) == ["traumatic brain injury", "tbi"]


def test_two_word_and_numeric_conditions_get_no_acronym():
    assert expand(["knee osteoarthritis"]) == ["knee osteoarthritis"]
    assert expand(["type 2 diabetes"]) == ["type 2 diabetes"]


def test_no_duplicate_acronyms():
    out = expand(["traumatic brain injury", "Traumatic brain injury."])
    assert out == ["traumatic brain injury", "tbi"]


def test_initials_the_registry_uses_are_admitted_whatever_the_words():
    assert expand(["chronic kidney disease"]) == ["chronic kidney disease", "ckd"]


def test_initials_no_registry_row_uses_are_not_a_target():
    assert expand(["post fusion late"]) == ["post fusion late"]


def test_without_a_registry_no_initials_are_invented():
    assert _expand_condition_keywords(["traumatic brain injury"]) == ["traumatic brain injury"]
