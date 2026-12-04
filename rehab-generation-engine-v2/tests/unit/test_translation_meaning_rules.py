"""Two ways a complete-looking translation still said something else.

1. Russian до means both "before" and "until". "Rest before exhaustion" rendered
   "отдыхайте до истощения" tells a patient to rest only once exhausted; the
   v1143 review found 53 rest/stop/finish instructions flipped this way.
2. "50,000" is fifty in Russian and Uzbek, where the comma is the decimal mark.
   The correct "50 000" used to fail the dropped-number rule because it was
   counted as two numbers.
"""

import pytest

from app.core.exercise_locale import _numbers, incomplete_translations, russian_before_reads_as_until


@pytest.mark.parametrize(
    ("english", "russian", "flagged"),
    [
        ("Rest before exhaustion.", "Отдыхайте до истощения.", True),
        ("Stop before technique worsens.", "Завершайте до ухудшения техники.", True),
        ("Pause before fatigue.", "Отдыхайте до усталости.", True),
        ("Lower the foot before balance is lost.", "Опустите стопу до потери равновесия.", True),
        ("Rest before exhaustion.", "Отдыхайте, не доводя себя до истощения.", False),
        ("Stop well before exhaustion.", "Остановитесь задолго до истощения.", False),
        ("Stop before technique worsens.", "Завершайте, прежде чем техника ухудшится.", False),
        ("Rest until leg pain eases.", "Отдыхайте до исчезновения боли в ноге.", False),
        ("Hold 30 seconds.", "Держите до усталости.", False),
    ],
)
def test_russian_before_that_reads_as_until(english, russian, flagged):
    assert russian_before_reads_as_until(english, russian) is flagged


def test_completeness_reports_before_read_as_until_in_russian_only():
    instructions = {
        "en": "Rest before exhaustion.",
        "ru": "Отдыхайте до истощения.",
        "uz-Latn": "Holdan toyishdan oldin dam oling.",
        "uz-Cyrl": "Ҳолдан тойишдан олдин дам олинг.",
    }
    assert incomplete_translations(instructions) == [("ru", "before_reads_as_until")]
    instructions["ru"] = "Отдыхайте, не доводя себя до истощения."
    assert incomplete_translations(instructions) == []


@pytest.mark.parametrize("grouped", ["50 000", "50\u00a0000", "50\u202f000"])
def test_thousands_grouping_is_the_same_number(grouped):
    assert _numbers("below 50,000 platelets", english=True) == _numbers(f"ниже {grouped} тромбоцитов")


def test_a_comma_in_a_translation_is_a_decimal_not_a_thousands_separator():
    assert _numbers("ниже 50,000 тромбоцитов") != _numbers("below 50,000 platelets", english=True)


def test_grouped_thousands_pass_and_a_changed_number_still_fails():
    base = {"uz-Latn": "Trombotsitlar 50\u202f000 dan past boʻlsa, toʻxtang.", "uz-Cyrl": "Тромбоцитлар 50\u202f000 дан паст бўлса, тўхтанг."}
    ok = {"en": "Stop if platelets are below 50,000.", "ru": "Остановитесь, если тромбоциты ниже 50\u202f000.", **base}
    assert incomplete_translations(ok) == []
    wrong = {**ok, "ru": "Остановитесь, если тромбоциты ниже 50,000."}
    assert ("ru", "dropped_number") in incomplete_translations(wrong)


def test_separate_numbers_are_not_merged():
    assert _numbers("rest 30, 60, 90 s", english=True) == _numbers("отдых 30, 60, 90 с")
    assert sorted(_numbers("2.5 kg, 3 sets").elements()) == ["2.5", "3"]


def test_fahrenheit_converted_to_celsius_is_not_a_dropped_number():
    instructions = {
        "en": "Keep the pool at 85°F as specified.",
        "ru": "Температура бассейна 29 °C, как указано.",
        "uz-Latn": "Hovuz harorati belgilanganidek 29 °C boʻlsin.",
        "uz-Cyrl": "Ҳовуз ҳарорати белгиланганидек 29 °C бўлсин.",
    }
    assert incomplete_translations(instructions) == []


def test_a_changed_metric_number_is_still_a_dropped_number():
    instructions = {
        "en": "Hold for 30 seconds.",
        "ru": "Удерживайте 20 секунд.",
        "uz-Latn": "30 soniya ushlab turing.",
        "uz-Cyrl": "30 сония ушлаб туринг.",
    }
    assert incomplete_translations(instructions) == [("ru", "dropped_number")]
