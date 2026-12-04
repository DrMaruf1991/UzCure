"""Language compliance check tests.

`looks_compliant(text, language)` is the post-LLM gate that triggers a
re-emit when the model output drifts to a different language. Tolerant by
design — only fails when the dominant script is clearly wrong.
"""

from __future__ import annotations

from app.features.plan_generation.domain import PlanLanguage
from app.features.plan_generation.infrastructure.language_check import (
    looks_compliant,
)


# ──────────────────────────────────────────────────────────────────────────
# Russian
# ──────────────────────────────────────────────────────────────────────────


def test_russian_pure_cyrillic_passes():
    text = "Пациент стабилен. Реабилитация проводится по протоколу."
    assert looks_compliant(text, PlanLanguage.RU) is True


def test_russian_pure_english_fails():
    text = "Patient is stable. Rehabilitation per protocol."
    assert looks_compliant(text, PlanLanguage.RU) is False


def test_russian_with_medical_abbreviations_passes():
    """Real RU clinical text mixes Cyrillic prose with Latin abbrev (BNP, EF, NYHA)."""
    text = (
        "Пациент 65 лет, СН NYHA II, EF 40%. BNP 350 пг/мл. "
        "Реабилитация 6MWT 4 раза в неделю. ICD I50.0."
    )
    assert looks_compliant(text, PlanLanguage.RU) is True


# ──────────────────────────────────────────────────────────────────────────
# Uzbek Latin (a separate contract from Uzbek Cyrillic)
# ──────────────────────────────────────────────────────────────────────────


def test_uzbek_cyrillic_is_rejected_when_latin_was_requested():
    text = "Бемор операциядан кейинги ҳолат. Тизза реабилитацияси."
    assert looks_compliant(text, PlanLanguage.UZ) is False


def test_uzbek_latin_passes():
    text = "Bemor otkir holatda. Mashqlar bajarilsin. Yotoq rejimi va nafas olish mashqlari."
    assert looks_compliant(text, PlanLanguage.UZ) is True


def test_uzbek_latin_sparse_markers_passes():
    """Earlier strict marker heuristic falsely failed Latin UZ with few o'/g' markers."""
    text = "Bemor stabil. Standart reabilitatsiya protokoli boshlandi."
    assert looks_compliant(text, PlanLanguage.UZ) is True


# ──────────────────────────────────────────────────────────────────────────
# English
# ──────────────────────────────────────────────────────────────────────────


def test_english_passes():
    text = "Patient is post-op day 5 after total knee replacement."
    assert looks_compliant(text, PlanLanguage.EN) is True


def test_english_with_minor_cyrillic_passes():
    """Tolerates incidental Cyrillic (patient names, transcribed comorbidities)."""
    text = "Patient on warfarin. " * 100 + " Иванов Иван"
    assert looks_compliant(text, PlanLanguage.EN) is True


def test_english_with_heavy_cyrillic_fails():
    text = "Patient. Реабилитация активна по протоколу. " * 20
    assert looks_compliant(text, PlanLanguage.EN) is False


# ──────────────────────────────────────────────────────────────────────────
# Edge cases
# ──────────────────────────────────────────────────────────────────────────


def test_empty_text_returns_false():
    assert looks_compliant("", PlanLanguage.UZ) is False
    assert looks_compliant("", PlanLanguage.RU) is False
    assert looks_compliant("", PlanLanguage.EN) is False


def test_no_letters_returns_true():
    """Numeric / punctuation-only text passes (rare in plan output)."""
    assert looks_compliant("123 456 ...", PlanLanguage.EN) is True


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
    assert looks_compliant(text, PlanLanguage.UZ_CYRILLIC) is True


def test_uzbek_cyrillic_with_latin_medical_terms_still_passes():
    text = "Бемор барқарор, NYHA II, БП 120/80. Юриш машқлари тавсия этилади."
    assert looks_compliant(text, PlanLanguage.UZ_CYRILLIC) is True


def test_uzbek_cyrillic_rejects_latin_dominant_output():
    # The model ignored the Cyrillic request and answered in Latin Uzbek —
    # non-compliant, so the pipeline re-emits.
    text = "Bemor barqaror. Reabilitatsiya protokol boʻyicha olib boriladi."
    assert looks_compliant(text, PlanLanguage.UZ_CYRILLIC) is False


# ──────────────────────────────────────────────────────────────────────────
# Russian ↔ Uzbek-Cyrillic discrimination (shared Cyrillic script)
#
# Regression: the RU and UZ_CYRILLIC branches used a Cyrillic-RATIO-only check,
# so a Russian plan requested as Uzbek-Cyrillic (and vice-versa) was wrongly
# accepted — an Uzbek-Cyrillic patient could receive a Russian plan. They must
# be distinguished by Uzbek-only (ў/қ/ғ/ҳ) vs Russian-only (ы/э/щ/ъ/ё) letters.
# ──────────────────────────────────────────────────────────────────────────

_RU = "Выполняйте три подхода по десять повторений. Прекратите при боли в груди или головокружении."
_UZC = "Ҳар куни ўн мартадан уч марта бажаринг. Кўкрак оғриғи ёки бош айланишида тўхтатинг."


def test_russian_text_rejected_when_uzbek_cyrillic_requested():
    assert looks_compliant(_RU, PlanLanguage.UZ_CYRILLIC) is False


def test_uzbek_cyrillic_text_rejected_when_russian_requested():
    assert looks_compliant(_UZC, PlanLanguage.RU) is False


def test_each_cyrillic_language_accepts_its_own():
    assert looks_compliant(_RU, PlanLanguage.RU) is True
    assert looks_compliant(_UZC, PlanLanguage.UZ_CYRILLIC) is True
    # Latin Uzbek and Cyrillic Uzbek are distinct output contracts.
    assert looks_compliant(_UZC, PlanLanguage.UZ) is False
