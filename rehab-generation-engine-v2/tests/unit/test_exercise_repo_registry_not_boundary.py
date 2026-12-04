"""Charter guard: the hardcoded condition->region map must never become a coverage boundary.

Mandatory Audit Foundation, Mandate 6 ("registry gaps do NOT limit disease
coverage") and Mandate 1 ("no hardcoded clinical rules as hidden clinical truth"),
at the retrieval-code layer.

`exercise_repo._REGION_TERMS` / `_KEYWORD_EXPANSIONS` are hardcoded clinical
condition->anatomy associations (audit finding P11). They are TOLERATED only
because they are strictly ADDITIVE: they seed Tier-1 of the candidate pool but
never gate it. A condition absent from these maps must still reach the registry
through the UNIVERSAL Tier-2 pass-through (`_expand_condition_keywords`) and the
Tier-3 generic fill in `SqlExerciseRepo.pool_for`.

If a future edit ever makes retrieval depend on membership in these maps — e.g.
by returning early when `_target_regions` is empty, or by dropping the universal
pass-through — the maps become a disease-coverage boundary and the charter is
violated one layer below the (removed) `_SPECIALTY_HINTS` router. This test locks
that door. It is intentionally hermetic (pure functions, no DB) so it runs in the
default lane, unlike the Postgres-gated repo integration tests.
"""

from app.features.plan_generation.infrastructure import exercise_repo as er

# Rare conditions deliberately NOT represented in the hardcoded maps. Verified
# absent 2026-07-21; picked to span neuro/immune/systemic so the property is not
# an accident of one specialty.
UNLISTED_CONDITIONS = ["sarcoidosis", "myasthenia", "amyloidosis", "scleroderma"]


def test_there_is_no_hardcoded_clinical_map_left_to_leak_into():
    """The premise this file guarded is now structural.

    The two tables it watched — a token→body-system synonym map and a region
    list — were a diagnosis → rehabilitation-target mapping in application code,
    running inside every generation (audit, 2026-09-06). They are gone, and with
    them the function that turned a condition into anatomy. What decides which
    registry rows a case reaches is layer 1's own `registry_targeting` and the
    registry's own vocabulary.
    """
    source = open(er.__file__, encoding="utf-8").read()
    assert "_KEYWORD_EXPANSIONS" not in source
    assert "_REGION_TERMS" not in source
    assert "_target_regions" not in source
    assert not hasattr(er, "_target_regions")


def test_no_condition_is_assigned_anatomy_by_the_server():
    """A body region comes from layer 1 or from nowhere."""
    source = open(er.__file__, encoding="utf-8").read()
    assert "regions = list(body_regions or ())" in source


def test_unlisted_condition_still_reaches_retrieval_via_universal_passthrough():
    """The load-bearing property: the raw condition survives into the Tier-2 ILIKE.

    This is what guarantees a registry-absent disease is still QUERIED against the
    registry's own applicable_conditions/name vocabulary — i.e. the map is additive,
    not a gate."""
    for cond in UNLISTED_CONDITIONS:
        expanded = er._expand_condition_keywords([cond])
        assert cond in expanded, (
            f"{cond} was dropped before Tier-2 retrieval — the region map has become "
            f"a coverage boundary (charter Mandate 6 violation)"
        )


def test_every_clinical_token_reaches_the_registry_on_its_own():
    """There is no membership to be had: a clinical token passes through or it
    is filtered as noise, and nothing in between decides for it."""
    for cond in UNLISTED_CONDITIONS:
        assert cond in er._expand_condition_keywords([cond]), (
            f"{cond} is filtered out and cannot reach the registry vocabulary"
        )


def test_the_words_a_clinician_writes_reach_the_registry():
    """Four letters, because no synonym table stands in for them any more."""
    for word in ("knee", "gait", "hand", "neck", "hip pain".split()[0]):
        if len(word) >= 4:
            assert word in er._expand_condition_keywords([word]), word


def test_narrative_noise_is_still_filtered():
    """By the registry, not by a word list: no registry row uses these words."""
    conditions = ("stroke_ischemic", "knee_osteoarthritis")
    tokens = frozenset({"stroke", "ischemic", "knee", "osteoarthritis", "gait", "training"})
    for noise in ("patient", "their", "there", "which", "history"):
        assert er._expand_condition_keywords(
            [noise], registry_conditions=conditions, registry_tokens=tokens
        ) == [], noise
    assert er._expand_condition_keywords(
        ["knee osteoarthritis", "gait training"], registry_conditions=conditions, registry_tokens=tokens
    ) == ["knee osteoarthritis", "gait training"]


def test_there_is_no_clinical_word_list_in_the_retrieval_code():
    """Admission and acronyms are decided by the registry's own tokens."""
    source = open(er.__file__, encoding="utf-8").read()
    assert "_CONDITION_STOPWORDS" not in source
    for clinical_word in ('"chronic"', '"acute"', '"bilateral"', '"rehabilitation"', '"strengthening"'):
        assert clinical_word not in source, clinical_word
