"""STAGING 2026-10-15/16 (jobs 8b015a6f en, 7d7c7567 uz): every plan's self-check
failed on `ru: foreign prose words: mmol` / `uz-cyrl: ... mmol`. "mmol" is four
lowercase letters with no digit or punctuation, so `_prose_shaped` called it
prose. A unit is identified by SHAPE AND POSITION, never by a vocabulary: a
lowercase Latin token that directly follows a number ("6,5 mmol", "500 mg",
"30 min") or is joined by "/" to another unit ("mmol/L", "mg/dl") is a
measurement, not a leaked English word.
"""

from app.features.plan_generation.domain import PlanLanguage
from app.features.plan_generation.infrastructure.language_check import (
    foreign_prose_words,
    undeclared_prose_words,
)


def test_a_unit_after_a_number_inside_cyrillic_prose_is_not_foreign():
    text = "Глюкоза натощак 6,5 mmol/L, контроль через 2 недели."
    assert foreign_prose_words(text, PlanLanguage.RU) == []
    assert foreign_prose_words(text.replace("mmol/L", "mmol"), PlanLanguage.UZ_CYRILLIC) == []
    assert undeclared_prose_words(text) == []


def test_a_unit_joined_by_a_slash_is_not_foreign():
    assert foreign_prose_words("Креатинин 1,4 mg/dl при поступлении.", PlanLanguage.RU) == []
    assert undeclared_prose_words("Доза 10 mmol/kg в сутки") == []


def test_a_leaked_english_word_is_still_reported():
    assert foreign_prose_words("Повторная reassessment через 2 недели.", PlanLanguage.RU) == ["reassessment"]
    assert undeclared_prose_words("Walk slowly около 10 минут") == ["slowly"]
    # Prose that merely stands near a number is still prose.
    assert foreign_prose_words("Через 2 weeks повторить.", PlanLanguage.RU) == ["weeks"]
