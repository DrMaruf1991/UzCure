"""Script compliance check tests.

What the server checks is the SCRIPT a plan language is written in: Latin for
en and uz, Cyrillic for ru and uz-Cyrl, by Unicode block. `observed_script`
reads the dominant script of a text (Latin abbreviations, units and brands
inside Cyrillic prose tolerated); `script_mismatch_paths` asks the same question
field by field. Which LANGUAGE a text is in, inside one script, is the model's
recognition: the word-list gate `looks_compliant` (English and Uzbek function
words, Uzbek-Latin apostrophe markers, Russian-only letters) is deleted
(SPEC-X4, owner spec 2026-10-04).
"""

from __future__ import annotations

import importlib

from app.features.plan_generation.domain import PlanLanguage
from app.features.plan_generation.infrastructure.language_check import (
    expected_script,
    observed_script,
    script_mismatch_paths,
)


def _complies(text: str, language: PlanLanguage) -> bool:
    return observed_script(text) == expected_script(language)


# ──────────────────────────────────────────────────────────────────────────
# Russian
# ──────────────────────────────────────────────────────────────────────────


def test_russian_pure_cyrillic_passes():
    text = "Пациент стабилен. Реабилитация проводится по протоколу."
    assert _complies(text, PlanLanguage.RU)
    assert script_mismatch_paths({"goal": text}, PlanLanguage.RU) == []


def test_russian_pure_english_fails():
    text = "Patient is stable. Rehabilitation per protocol."
    assert not _complies(text, PlanLanguage.RU)
    assert script_mismatch_paths({"goal": text}, PlanLanguage.RU) == ["goal"]


def test_russian_with_medical_abbreviations_passes():
    """Real RU clinical text mixes Cyrillic prose with Latin abbrev (BNP, EF, NYHA)."""
    text = (
        "Пациент 65 лет, СН NYHA II, EF 40%. BNP 350 пг/мл. "
        "Реабилитация 6MWT 4 раза в неделю. ICD I50.0."
    )
    assert _complies(text, PlanLanguage.RU)
    assert script_mismatch_paths({"goal": text}, PlanLanguage.RU) == []


# ──────────────────────────────────────────────────────────────────────────
# Uzbek Latin (a separate contract from Uzbek Cyrillic)
# ──────────────────────────────────────────────────────────────────────────


def test_uzbek_cyrillic_is_rejected_when_latin_was_requested():
    text = "Бемор операциядан кейинги ҳолат. Тизза реабилитацияси."
    assert not _complies(text, PlanLanguage.UZ)
    assert script_mismatch_paths({"goal": text}, PlanLanguage.UZ) == ["goal"]


def test_uzbek_latin_passes():
    text = "Bemor otkir holatda. Mashqlar bajarilsin. Yotoq rejimi va nafas olish mashqlari."
    assert _complies(text, PlanLanguage.UZ)
    assert script_mismatch_paths({"goal": text}, PlanLanguage.UZ) == []


def test_uzbek_latin_sparse_markers_passes():
    """Script, not markers: Latin Uzbek with no o'/g' letters at all is Latin."""
    text = "Bemor stabil. Standart reabilitatsiya protokoli boshlandi."
    assert _complies(text, PlanLanguage.UZ)


# ──────────────────────────────────────────────────────────────────────────
# English
# ──────────────────────────────────────────────────────────────────────────


def test_english_passes():
    text = "Patient is post-op day 5 after total knee replacement."
    assert _complies(text, PlanLanguage.EN)
    assert script_mismatch_paths({"goal": text}, PlanLanguage.EN) == []


def test_english_with_minor_cyrillic_is_latin_dominant():
    """The aggregate reading tolerates incidental Cyrillic (a name); the field check does not."""
    text = "Patient stable. " * 100 + " Иванов Иван"
    assert _complies(text, PlanLanguage.EN)
    assert script_mismatch_paths({"goal": text}, PlanLanguage.EN) == ["goal"]


def test_english_with_heavy_cyrillic_fails():
    text = "Patient. Реабилитация активна по протоколу. " * 20
    assert not _complies(text, PlanLanguage.EN)


# ──────────────────────────────────────────────────────────────────────────
# Edge cases
# ──────────────────────────────────────────────────────────────────────────


def test_empty_text_has_no_script():
    assert observed_script("") == "unknown"
    assert script_mismatch_paths({"goal": ""}, PlanLanguage.RU) == []


def test_no_letters_has_no_script():
    """Numeric / punctuation-only text is absence of evidence, not a wrong script."""
    assert observed_script("123 456 ...") == "unknown"
    assert script_mismatch_paths({"goal": "123 456 ..."}, PlanLanguage.EN) == []


# ──────────────────────────────────────────────────────────────────────────
# Uzbek Cyrillic (4th generation language — Ўзбекча, кирилл алифбоси)
# ──────────────────────────────────────────────────────────────────────────


def test_uzbek_cyrillic_string_maps_to_enum():
    assert PlanLanguage.from_str("uz-cyrl") is PlanLanguage.UZ_CYRILLIC
    assert PlanLanguage.from_str("uzbek_cyrillic") is PlanLanguage.UZ_CYRILLIC
    assert PlanLanguage.from_str("kirill") is PlanLanguage.UZ_CYRILLIC
    # plain Uzbek still resolves to Latin Uzbek, not Cyrillic
    assert PlanLanguage.from_str("uz") is PlanLanguage.UZ
    assert PlanLanguage.from_str("uzbek") is PlanLanguage.UZ


def test_uzbek_cyrillic_pure_cyrillic_passes():
    text = "Бемор барқарор. Реабилитация протокол бўйича олиб борилади."
    assert _complies(text, PlanLanguage.UZ_CYRILLIC)
    assert script_mismatch_paths({"goal": text}, PlanLanguage.UZ_CYRILLIC) == []


def test_uzbek_cyrillic_with_latin_medical_terms_still_passes():
    text = "Бемор барқарор, NYHA II, БП 120/80. Юриш машқлари тавсия этилади."
    assert _complies(text, PlanLanguage.UZ_CYRILLIC)
    assert script_mismatch_paths({"goal": text}, PlanLanguage.UZ_CYRILLIC) == []


def test_uzbek_cyrillic_rejects_latin_dominant_output():
    # The model ignored the Cyrillic request and answered in Latin Uzbek.
    text = "Bemor barqaror. Reabilitatsiya protokol boʻyicha olib boriladi."
    assert not _complies(text, PlanLanguage.UZ_CYRILLIC)
    assert script_mismatch_paths({"goal": text}, PlanLanguage.UZ_CYRILLIC) == ["goal"]


def test_the_word_list_gate_is_gone():
    module = importlib.import_module("app.features.plan_generation.infrastructure.language_check")
    for name in ("looks_compliant", "_UZBEK_WORDS", "_ENGLISH_WORDS", "_UZBEK_LATIN_MARKERS", "_RUSSIAN_ONLY_CYR"):
        assert not hasattr(module, name), name
