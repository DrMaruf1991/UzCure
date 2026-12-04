"""Mixed-language clinical prose must be detectable, not silently accepted.

Measured on production plan 33b3688a, generated with output_language=ru: the
phase duration read "примерно 1 неделя; переход раньше или позже по результатам
reassessment" — an English word inside Russian clinical text — while the plan's
own language self-check reported ``consistent: True, mismatches: []``.

It was not a bug in the check so much as the check measuring a different thing.
``observed_script`` compares DOMINANT script and deliberately tolerates 20%
Latin, because BNP, NYHA, ICD-10, mg/ml and drug brands legitimately sit inside
Cyrillic prose and a stricter bar fails real plans. That tolerance is correct.
It is also exactly why one stray prose word survives it.

So ``foreign_prose_words`` measures the other thing, and these tests hold the
line between the two: a word is reported only when its SHAPE says prose —
four or more characters, all lowercase, no digits, no code punctuation. Nothing
here knows what a drug or a scale is called, because a clinical vocabulary
table is precisely what this platform must not grow.

The trade is stated openly in the implementation: a wrong-language sentence
that opens with a capital is missed. Under-reporting is the safe direction —
a detector that flagged every drug brand would be switched off.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.domain import PlanLanguage
from app.features.plan_generation.infrastructure.language_check import foreign_prose_words


def test_the_production_defect_is_now_detected():
    """The exact string that shipped, from the real payload."""
    text = "примерно 1 неделя; переход раньше или позже по результатам reassessment"
    assert foreign_prose_words(text, PlanLanguage.RU) == ["reassessment"]


def test_several_foreign_words_are_all_reported_in_order():
    text = "Выполнять exercises ежедневно with поддержкой"
    assert foreign_prose_words(text, PlanLanguage.RU) == ["exercises", "with"]


@pytest.mark.parametrize(
    "text",
    [
        "Оценка по шкале NYHA II, BNP 450 pg/ml",
        "Диагноз ICD-10 I60, сатурация SpO2 95%",
        "Терапия по протоколу AHA/ASA 2016",
        "Доза 100 мг, объём 5 ml, вес 70 kg",
        "Индекс EF ниже 50%",
        "Оценка ADL и MRC ежедневно",
    ],
)
def test_abbreviations_units_and_codes_are_not_prose(text):
    """These are why the script check tolerates Latin in the first place. If
    this detector flagged them it would be turned off, and the real defect
    would go back to being invisible."""
    assert foreign_prose_words(text, PlanLanguage.RU) == []


@pytest.mark.parametrize(
    "text",
    [
        "Препарат Aspirin 100 мг ежедневно",
        "Принимать Warfarin под контролем INR",
        "Назначен Clopidogrel на 12 месяцев",
    ],
)
def test_drug_brands_are_not_reported(text):
    """Capitalisation is the structural line that keeps a brand dictionary out
    of the codebase. A brand list would be a hidden clinical rule table."""
    assert foreign_prose_words(text, PlanLanguage.RU) == []


def test_uzbek_cyrillic_is_checked_too():
    text = "Ҳафтасига 3 марта, however давом эттиринг"
    assert foreign_prose_words(text, PlanLanguage.UZ_CYRILLIC) == ["however"]


@pytest.mark.parametrize("language", [PlanLanguage.EN, PlanLanguage.UZ])
def test_latin_script_languages_report_nothing(language):
    """A Latin word in a Latin-script plan is not evidence of anything."""
    assert foreign_prose_words("Perform the exercises daily with support", language) == []


def test_a_latin_only_fragment_is_not_judged():
    """A citation or a URL on its own line was never part of the Cyrillic prose,
    so it is not measured against a Cyrillic expectation."""
    text = "Упражнения ежедневно.\nSee https://example.org/guideline for details"
    assert foreign_prose_words(text, PlanLanguage.RU) == []


def test_empty_and_whitespace_are_safe():
    assert foreign_prose_words("", PlanLanguage.RU) == []
    assert foreign_prose_words("   ", PlanLanguage.RU) == []


def test_repeated_words_are_reported_once():
    text = "Делать exercises, затем ещё exercises, и снова exercises"
    assert foreign_prose_words(text, PlanLanguage.RU) == ["exercises"]


def test_the_known_limitation_is_stated_by_a_test():
    """Documents what this deliberately does NOT catch, so a future reader
    finds the trade-off recorded rather than mistaking it for a bug."""
    text = "Оценка состояния. Reassessment после каждой фазы"
    assert foreign_prose_words(text, PlanLanguage.RU) == []
