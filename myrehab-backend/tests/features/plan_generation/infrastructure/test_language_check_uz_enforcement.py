"""UZ output-language enforcement (audit fix C-8).

Root defect: `looks_compliant(text, PlanLanguage.UZ)` returned True
unconditionally — and UZ is the DEFAULT language, so an English- or
Russian-labelled-UZ plan reached Uzbek patients unchecked. These tests pin the
new high-confidence wrong-language rejection while keeping legitimate Latin
Uzbek (and mixed medical abbreviations) passing.
"""

from __future__ import annotations

from app.features.plan_generation.domain import PlanLanguage
from app.features.plan_generation.infrastructure.language_check import looks_compliant

UZ = PlanLanguage.UZ


# ── wrong language is now REJECTED (was silently accepted) ──────────────────


def test_english_labelled_uz_is_rejected():
    text = "The patient should perform these exercises daily for three weeks."
    assert looks_compliant(text, UZ) is False


def test_russian_labelled_uz_is_rejected():
    # Russian-only letters (ы in "мышц"), no Uzbek-Cyrillic letters.
    text = "Пациенту рекомендуется выполнять упражнения для мышц ежедневно."
    assert looks_compliant(text, UZ) is False


# ── legitimate Uzbek still PASSES (no false rejects) ────────────────────────


def test_latin_uzbek_passes():
    text = "Bemor uchun kunlik mashqlar: har kuni 3 marta takrorlang, nafas olish."
    assert looks_compliant(text, UZ) is True


def test_cyrillic_uzbek_is_not_latin_uzbek():
    text = "Бемор учун кунлик машқлар. Ҳолат барқарор."  # қ, Ҳ are Uzbek-only
    assert looks_compliant(text, UZ) is False


def test_uzbek_with_medical_abbreviations_passes():
    text = "NYHA II bemorga kunlik yengil mashqlar, RPE 11-13, nafas olish mashqlari."
    assert looks_compliant(text, UZ) is True


def test_short_uzbek_not_falsely_rejected():
    # Few tokens, Uzbek signal present — must not trip the English rule.
    assert looks_compliant("Bemor stabil, standart reabilitatsiya boshlandi.", UZ) is True
