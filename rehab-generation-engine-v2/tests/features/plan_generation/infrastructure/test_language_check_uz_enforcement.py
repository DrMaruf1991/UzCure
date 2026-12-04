"""UZ output-script enforcement (audit fix C-8).

Root defect: the UZ check returned True unconditionally — and UZ is the DEFAULT
language, so a Cyrillic plan labelled UZ reached Latin-reading Uzbek patients
unchecked. UZ is Uzbek in LATIN script; these tests pin that a value in the
other script is rejected while legitimate Latin Uzbek (and mixed medical
abbreviations) passes.

Script only. The English-vs-Uzbek word lists that `looks_compliant` read
(SPEC-X4) are deleted: which language a Latin text is in is the model's
recognition, not a server vocabulary.
"""

from __future__ import annotations

from app.features.plan_generation.domain import PlanLanguage
from app.features.plan_generation.infrastructure.language_check import (
    expected_script,
    observed_script,
    script_mismatch_paths,
)

UZ = PlanLanguage.UZ


def _rejected(text: str) -> bool:
    return observed_script(text) != expected_script(UZ) and script_mismatch_paths({"goal": text}, UZ) == ["goal"]


# ── the other script is REJECTED (was silently accepted) ────────────────────


def test_russian_labelled_uz_is_rejected():
    text = "Пациенту рекомендуется выполнять упражнения для мышц ежедневно."
    assert _rejected(text)


def test_cyrillic_uzbek_is_not_latin_uzbek():
    text = "Бемор учун кунлик машқлар. Ҳолат барқарор."
    assert _rejected(text)


def test_one_cyrillic_word_in_a_latin_field_is_a_wrong_script_field():
    assert script_mismatch_paths({"goal": "Bemor uchun kunlik mashqlar, ҳолат barqaror."}, UZ) == ["goal"]


# ── legitimate Uzbek still PASSES (no false rejects) ────────────────────────


def test_latin_uzbek_passes():
    text = "Bemor uchun kunlik mashqlar: har kuni 3 marta takrorlang, nafas olish."
    assert not _rejected(text)
    assert script_mismatch_paths({"goal": text}, UZ) == []


def test_uzbek_with_medical_abbreviations_passes():
    text = "NYHA II bemorga kunlik yengil mashqlar, RPE 11-13, nafas olish mashqlari."
    assert script_mismatch_paths({"goal": text}, UZ) == []


def test_short_uzbek_not_falsely_rejected():
    assert script_mismatch_paths({"goal": "Bemor stabil, standart reabilitatsiya boshlandi."}, UZ) == []
