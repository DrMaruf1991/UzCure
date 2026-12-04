"""Uzbek Latin and Uzbek Cyrillic are one text in two scripts.

561 exercise names and instructions said different things in each script, and
the lossy `cyrillic_to_latin` could not see it (ц -> s, е -> e always), nor a
loanword misspelt in Cyrillic (функсия, аероб), nor a native т+с written as ц
(ҳаракациз) by `latin_to_cyrillic`. These pin the checks that now can.
"""

import pytest

from app.core.exercise_locale import (
    cyrillic_loanword_misspellings,
    incomplete_translations,
    russian_word_stems,
    name_translation_problems,
    uzbek_parity_problems,
    uzbek_script_mismatches,
)
from app.core.uzbek_translit import cyrillic_to_latin_strict


@pytest.mark.parametrize(
    ("cyrillic", "latin"),
    [
        ("операция", "operatsiya"),   # ц between vowels
        ("реабилитация", "reabilitatsiya"),
        ("функция", "funksiya"),      # ц after a consonant
        ("церебрал", "serebral"),     # ц word-initially
        ("эксцентрик", "ekssentrik"),
        ("аэроб", "aerob"),           # э is always e
        ("диетолог", "diyetolog"),    # е after a vowel
        ("Ечинг", "Yeching"),         # е word-initially, capital kept
        ("келинг", "keling"),         # е after a consonant
        ("Ўтиринг", "Oʻtiring"),      # ў -> oʻ with U+02BB
        ("ғилдирак", "gʻildirak"),
        ("таълим", "taʼlim"),         # ъ -> U+02BC
        ("ҳаракатсиз", "harakatsiz"),
        ("SpO2 назорати", "SpO2 nazorati"),  # Latin and digits pass through
    ],
)
def test_strict_transliteration_applies_the_official_rules(cyrillic, latin):
    assert cyrillic_to_latin_strict(cyrillic) == latin


def test_same_text_in_both_scripts_has_no_mismatch():
    assert uzbek_script_mismatches(
        "Toʻshakda yotgan holda toʻpiqlarni yuqoriga va pastga harakatlantiring.",
        "Тўшакда ётган ҳолда тўпиқларни юқорига ва пастга ҳаракатлантиринг.",
    ) == []


def test_ascii_apostrophes_in_latin_do_not_hide_a_match():
    assert uzbek_script_mismatches("To'piq", "Тўпиқ") == []


@pytest.mark.parametrize(
    ("latin", "cyrillic"),
    [
        ("Zinapoyaga chiqish", "Олдинга қадам билан зинага чиқиш"),  # different words
        ("Qon aylanishi uchun 20 marta", "20 марта"),                 # clause dropped
        ("aerob", "аероб"),
    ],
)
def test_different_text_is_a_mismatch(latin, cyrillic):
    assert uzbek_script_mismatches(latin, cyrillic)


@pytest.mark.parametrize("word", ["ҳаракациз", "аломациз", "оғрица", "қайца", "Оғрица, тўхтанг", "қайцангиз"])
def test_native_t_plus_s_written_as_tse_is_caught(word):
    assert "uzbek_cyrillic_ts_written_as_tse" in uzbek_parity_problems(None, word)


@pytest.mark.parametrize(
    "word",
    ["операция", "функция", "матрица", "матрицаси", "трапеция", "цикл", "функционал",
     "тромбоцит", "стационар", "процессор", "қайтса", "ҳаракатсиз", "бажарса"],
)
def test_loanword_tse_and_native_ts_pass(word):
    assert "uzbek_cyrillic_ts_written_as_tse" not in uzbek_parity_problems(None, word)


def test_latin_apostrophe_letters_are_required():
    assert "uzbek_latin_apostrophe" in uzbek_parity_problems("to'g'ri", None)
    assert "uzbek_latin_apostrophe" in uzbek_parity_problems("to‘g‘ri", None)
    assert uzbek_parity_problems("toʻgʻri taʼlim", None) == []


COMPLETE_NAME = {"en": "Calf Raises", "ru": "Подъёмы на носки", "uz": "Oyoq uchida koʻtarilish",
                 "uz-Latn": "Oyoq uchida koʻtarilish", "uz-Cyrl": "Оёқ учида кўтарилиш"}


def test_a_complete_consistent_name_passes():
    assert name_translation_problems(COMPLETE_NAME) == []


@pytest.mark.parametrize("locale", ["en", "ru", "uz", "uz-Latn", "uz-Cyrl"])
def test_each_missing_name_locale_is_reported(locale):
    names = {**COMPLETE_NAME, locale: ""}
    assert (locale, "missing_name") in name_translation_problems(names)


def test_name_problems_cover_uz_key_divergence_and_script_mismatch():
    diverged = {**COMPLETE_NAME, "uz": "Tovonni koʻtarish"}
    assert ("uz", "uz_differs_from_uz_latn") in name_translation_problems(diverged)
    other_words = {**COMPLETE_NAME, "uz-Cyrl": "Товонни кўтариш"}
    assert ("uz-Cyrl", "uzbek_scripts_diverge") in name_translation_problems(other_words)


def test_instruction_completeness_now_reports_script_divergence():
    instructions = {
        "en": "Lie on your back. Hold 20 seconds.",
        "ru": "Лягте на спину. Удерживайте 20 секунд.",
        "uz-Latn": "Chalqancha yoting. 20 soniya ushlab turing.",
        "uz-Cyrl": "Чалқанча ётинг. 20 сония.",
    }
    assert ("uz-Cyrl", "uzbek_scripts_diverge") in incomplete_translations(instructions)
    instructions["uz-Cyrl"] = "Чалқанча ётинг. 20 сония ушлаб туринг."
    assert incomplete_translations(instructions) == []


RUSSIAN = russian_word_stems([
    "Инфекция и деменция. Консистенция пищи, порция, реакция на фасцию, функциональный.",
    "Атаксия, эпилепсия, флексия и компрессия. Абдукция бедра.",
])


def test_script_comparison_cannot_see_s_for_tse_after_a_consonant():
    """Both spellings read back as funksiya: the reason the Russian check exists."""
    assert uzbek_script_mismatches("funksiya", "функсия") == []


@pytest.mark.parametrize(
    "misspelt",
    ["инфексия", "деменсияда", "консистенсия", "порсия", "реаксия", "фассияга", "функсионал", "абдуксия"],
)
def test_loanword_written_with_s_for_russian_tse_is_caught(misspelt):
    assert cyrillic_loanword_misspellings(misspelt, RUSSIAN) == [misspelt]


@pytest.mark.parametrize(
    "correct",
    ["инфекция", "деменцияда", "атаксия", "эпилепсия", "флексия", "компрессия", "тавсия", "абдукция", "функционал"],
)
def test_correct_spellings_and_native_words_pass(correct):
    assert cyrillic_loanword_misspellings(correct, RUSSIAN) == []
