"""A registry exercise's name comes from the registry, not from the model.

`exercise_library.display_name` is a curated four-language field that was used
only as a PROMPT SEED — the model's re-translation was kept. Measured on
production 2026-08-30, where every exercise was `origin=registry` and
`invented_exercise_count = 0`:

    TKA_HAMSTRING_STRETCH_001   stored uz  "Son orqa mushaklarini choʻzish"
                                v5-uz      "... choʻzish"
                                v6-uz      "... chozish"      (same run, differs)
                                uz-Cyrl    "... чозиш"        (should be "чўзиш")
    TKA_GAIT_TRAINING_001       stored uz  "Yurish mashqi"
                                model uz   "Yordamchi vosita bilan yurishni
                                            mashq qildirish"

One stored name became many generated ones, non-deterministically, sometimes
with wrong Uzbek orthography. Binding the plan to the registry makes the name
deterministic and re-uses translations that were already reviewed.

Invented exercises (registry misses) keep the model's name — they have no
registry row — and remain subject to the language gate like any authored text.
"""

from __future__ import annotations

from types import SimpleNamespace

from app.features.plan_generation.application.registry_naming import (
    registry_display_name,
)

CANDIDATE = SimpleNamespace(
    exercise_id="TKA_HAMSTRING_STRETCH_001",
    canonical_name="Hamstring Stretch",
    display_name_en="Hamstring Stretch",
    display_name_ru="Растяжка задней поверхности бедра",
    display_name_uz="Son orqa mushaklarini choʻzish",
    display_name_uz_latn="Son orqa mushaklarini choʻzish",
    display_name_uz_cyrl="Сон орқа мушакларини чўзиш",
)

# Verbatim from production (ACL_LUNGE_001). The authored Cyrillic is a real
# TRANSLATION; transliterating the Latin name produces a different, wrong word.
AUTHORED_CYRILLIC = SimpleNamespace(
    exercise_id="ACL_LUNGE_001",
    canonical_name="Forward Lunges",
    display_name_en="Forward Lunges",
    display_name_ru="Выпады вперёд",
    display_name_uz="Oldinga qadam tashlab choqqayish",
    display_name_uz_latn="Oldinga qadam tashlab choqqayish",
    display_name_uz_cyrl="Олдинга қадам ташлаб чўккалаб ўтириш",
)


def test_authored_cyrillic_beats_transliteration() -> None:
    """Transliteration is NOT translation.

    Deriving Cyrillic with latin_to_cyrillic() disagreed with the authored
    `uz-Cyrl` for 744 of 2461 production exercises (measured 2026-08-31):
    ACL_LUNGE_001 became "Олдинга қадам ташлаб чоққайиш" instead of the authored
    "Олдинга қадам ташлаб чўккалаб ўтириш", and ANKLE_CALF_RAISE_001 became
    "Товонни котариш" instead of "Товонни кўтариш".
    """
    assert (
        registry_display_name(AUTHORED_CYRILLIC, "uz-cyrl")
        == "Олдинга қадам ташлаб чўккалаб ўтириш"
    )


def test_authored_uzbek_latin_is_preferred_over_the_legacy_alias() -> None:
    """32 production rows have `uz` disagreeing with `uz-Latn`."""
    candidate = SimpleNamespace(
        exercise_id="X", canonical_name="Calf Raise",
        display_name_en="Calf Raise", display_name_ru=None,
        display_name_uz="legacy alias value",
        display_name_uz_latn="Tovonni koʻtarish",
        display_name_uz_cyrl="Товонни кўтариш",
    )
    assert registry_display_name(candidate, "uz") == "Tovonni koʻtarish"
    assert registry_display_name(candidate, "uz-cyrl") == "Товонни кўтариш"


def test_missing_authored_cyrillic_is_unavailable() -> None:
    candidate = SimpleNamespace(
        exercise_id="X", canonical_name="Bridge",
        display_name_en="Bridge", display_name_ru=None,
        display_name_uz="Koʻprik", display_name_uz_latn="Koʻprik",
        display_name_uz_cyrl=None,
    )
    assert registry_display_name(candidate, "uz-cyrl") is None


def test_each_language_gets_the_registrys_own_name() -> None:
    assert registry_display_name(CANDIDATE, "en") == "Hamstring Stretch"
    assert registry_display_name(CANDIDATE, "ru") == "Растяжка задней поверхности бедра"
    assert registry_display_name(CANDIDATE, "uz") == "Son orqa mushaklarini choʻzish"


def test_uzbek_cyrillic_reuses_the_authored_translation() -> None:
    cyrillic = registry_display_name(CANDIDATE, "uz-cyrl")
    assert cyrillic is not None
    # Correct Uzbek Cyrillic for "choʻzish" carries ў, which the model's own
    # rendering ("чозиш") did not.
    assert "ў" in cyrillic
    assert all(ch not in cyrillic for ch in "aeiouq")  # fully transliterated


def test_english_fallback_is_never_mangled_into_pseudo_cyrillic() -> None:
    english_only = SimpleNamespace(
        exercise_id="X1", canonical_name="Tai Chi",
        display_name_en="Tai Chi", display_name_ru=None, display_name_uz=None,
    )
    assert registry_display_name(english_only, "uz-cyrl") is None
