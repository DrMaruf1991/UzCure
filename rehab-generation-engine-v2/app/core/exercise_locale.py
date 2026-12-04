"""Canonical locale identifiers shared by stored exercise content consumers."""

import re
from collections import Counter


def exercise_locale(value: str | None) -> str | None:
    """The stored-content key of the language `value` names (any accepted spelling), or None.

    One map (PlanLanguage.match + storage_key), not a table of its own (root NEW-3)."""
    from app.features.plan_generation.domain.entities import PlanLanguage

    language = PlanLanguage.match(value) if isinstance(value, str) else None
    return language.storage_key if language is not None else None


def _plan_language_by_storage_key() -> dict[str, str]:
    from app.features.plan_generation.domain.entities import PlanLanguage

    return {language.storage_key: language.value for language in PlanLanguage}


def stored_instruction(instructions: dict | None, language: str | None) -> str | None:
    """Select the requested locale without disguising English as a translation.

    A stored row is a localization only when it is one (N2): structurally intact
    text in the locale's own script - the contract registry names already meet,
    `validated_registry_text` - and, for a translated locale, not the English
    instruction itself. Anything else is MISSING, so every consumer (the
    presentation binding, gap routing to targeted retrieval, search coverage)
    reads the same absence instead of presenting English as a translation.
    """
    if not isinstance(instructions, dict):
        return None
    locale = exercise_locale(language)
    value = instructions.get(locale)
    if locale == "uz-Latn" and not (isinstance(value, str) and value.strip()):
        value = instructions.get("uz")
    if locale is None or not (isinstance(value, str) and value.strip()):
        return None
    from app.features.plan_generation.application.registry_naming import validated_registry_text
    from app.features.plan_generation.domain.entities import PlanLanguage

    if validated_registry_text(value, PlanLanguage(_plan_language_by_storage_key()[locale]), line_breaks=True) is None:
        return None
    english = instructions.get("en")
    if locale != "en" and isinstance(english, str) and value.strip() == english.strip():
        return None
    return value


# A translation that is present but abridged passes every presence check, and
# the original registry shipped 250+ of them (a Russian wall slide stopped
# mid-sentence; Uzbek counted seconds as "son", i.e. "number"). These are the
# objective signs that part of the English instruction never reached the
# patient; semantic equivalence still needs a human.
TRANSLATED_INSTRUCTION_LOCALES = ("ru", "uz-Latn", "uz-Cyrl")
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+(?=[\"«(]?[A-ZА-ЯЁЎҚҒҲ0-9])")
_TERMINAL = re.compile(r"[.!?)»\"”…]\s*$")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
# 50,000 in English is 50 000 in Russian and Uzbek, where the comma is the decimal
# mark: "50,000" there reads as fifty. So a comma groups thousands only in the
# English; a translation groups them with a space (or a no-break space), and a
# translated "50,000" stays a different number from the English 50,000.
_ENGLISH_THOUSANDS = re.compile(r"(?<![\d.,])\d{1,3}(?:,\d{3})+(?![\d]|[.,]\d)")
_SPACED_THOUSANDS = re.compile(r"(?<![\d.,])\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?![\d]|[.,]\d)")


def _numbers(text: str, *, english: bool = False) -> Counter:
    grouping = _ENGLISH_THOUSANDS if english else _SPACED_THOUSANDS
    ungrouped = grouping.sub(lambda m: re.sub(r"[, \u00a0\u202f]", "", m.group(0)), text)
    return Counter(_NUMBER.findall(ungrouped))
# Fahrenheit is imperial too: 85°F is 29 °C in the translations (HIP_AQUATIC_001).
_IMPERIAL = re.compile(r"\d\s*(?:-?(?:inch|inches|in\b|ft\b|feet|foot|lbs?\b|pounds?|miles?|yards?)|\"|°\s*F\b|degrees?\s+F(?:ahrenheit)?\b)", re.I)
_SECONDS_AS_NUMBER = re.compile(r"\d\s+(?:son|сон)(?=[).,;]|$)")
# Uzbek Latin writes o‘/g‘ and the glottal stop with apostrophes; Cyrillic has letters for them.
_LATIN_APOSTROPHE = re.compile("[‘’ʻʼ'`]")


# "Rest BEFORE exhaustion" translated as "отдыхайте до истощения" reads as "rest
# UNTIL exhaustion": the Russian preposition до means both, and the review found
# 53 rest/stop/finish instructions whose safety meaning had flipped this way.
# Negated or distance phrasings ("не доводя до", "задолго до") are unambiguous.
_BEFORE = re.compile(r"\b(?:before|prior)\b", re.IGNORECASE)
_UNTIL = re.compile(r"\buntil\b", re.IGNORECASE)
_RU_BARE_DO = re.compile(
    r"(?<!не доводя )(?<!не доводя себя )(?<!задолго )(?<!не доходя )(?<!доводите )"
    r"(?<!не тренируйтесь )(?<!не занимайтесь )(?<!удерживая )(?<!работы )"
    r"\bдо\s+(?:\w+\s+)?(?:истощ|устал|изнеможен|утомлен|усилени|потер|появлени|возникновени|"
    r"ухудшени|нарастани|наступлени|чрезмерн|сильн|выраженн|влияни|резк|головокружен|одышк)\w*",
    re.IGNORECASE,
)


def russian_before_reads_as_until(english: str | None, russian: str | None) -> bool:
    """True when the English says before and the Russian says a bare до <state>."""
    if not isinstance(english, str) or not isinstance(russian, str):
        return False
    return bool(_BEFORE.search(english) and not _UNTIL.search(english) and _RU_BARE_DO.search(russian))


def sentence_count(text: str) -> int:
    return len([part for part in _SENTENCE_BREAK.split(text.strip()) if part])


_UZBEK_WORD = re.compile(r"[\wʻʼ]+")
_NON_LETTER_APOSTROPHE = re.compile("['‘’`]")


def uzbek_script_mismatches(latin: str | None, cyrillic: str | None) -> list[tuple[str, str]]:
    """Word pairs where the Uzbek Cyrillic is not the Uzbek Latin in the other script.

    Uzbek has one text and two alphabets. Both locales were authored separately,
    and 561 exercise texts said different things in each script (a qualifier in
    one, missing from the other). The Cyrillic is read back with the official
    orthography rules, so an е/э error (аероб for аэроб) fails too. A с written
    for ц after a consonant (функсия) reads back as the same Latin and is caught
    by `cyrillic_loanword_misspellings` instead.
    """
    from app.core.uzbek_orthography import normalise_uzbek_latin
    from app.core.uzbek_translit import cyrillic_to_latin_strict

    latin_words = _UZBEK_WORD.findall((normalise_uzbek_latin(latin or "") or "").lower())
    cyrillic_words = _UZBEK_WORD.findall(cyrillic_to_latin_strict(cyrillic or "").lower())
    if len(latin_words) != len(cyrillic_words):
        return [(" ".join(latin_words), " ".join(cyrillic_words))]
    return [(a, b) for a, b in zip(latin_words, cyrillic_words) if a != b]


# ц is a loanword letter (операция, функция). A native stem ending in т followed
# by the suffixes -сиз, -са, -син is spelt тс: ҳаракатсиз, оғритса, қайтса. The
# backend's latin_to_cyrillic turns every "ts" into ц, and read back by the
# official rules "ҳаракациз" still gives "harakatsiz", so the script comparison
# cannot see it; this rule does. матрица is the one loanword ending in -ца.
_NATIVE_TS_AS_TSE = re.compile(r"(?<!матри)ц(?=из|а(?:нгиз|нг)?(?!\w)|ин(?:лар)?(?!\w))", re.IGNORECASE)


def uzbek_parity_problems(latin: str | None, cyrillic: str | None) -> list[str]:
    """Deterministic defects shared by exercise names and instructions."""
    problems = []
    if isinstance(cyrillic, str) and _NATIVE_TS_AS_TSE.search(cyrillic):
        problems.append("uzbek_cyrillic_ts_written_as_tse")
    if isinstance(latin, str) and _NON_LETTER_APOSTROPHE.search(latin):
        problems.append("uzbek_latin_apostrophe")
    if isinstance(latin, str) and isinstance(cyrillic, str) and uzbek_script_mismatches(latin, cyrillic):
        problems.append("uzbek_scripts_diverge")
    return problems


_CONSONANT_S = re.compile(r"(?<=[бвгджзйклмнпрстфхчшқғҳ])с(?=[иеая])", re.IGNORECASE)
_CYRILLIC_WORD = re.compile(r"[а-яёўқғҳ]+", re.IGNORECASE)


def russian_word_stems(texts) -> set[str]:
    """Every lower-case Russian word in `texts`, for `cyrillic_loanword_misspellings`."""
    return {word.lower() for text in texts if isinstance(text, str) for word in _CYRILLIC_WORD.findall(text)}


def cyrillic_loanword_misspellings(cyrillic: str | None, russian_words: set[str]) -> list[str]:
    """Uzbek Cyrillic loanwords written with с where Russian, their source, has ц.

    Uzbek Cyrillic keeps the Russian spelling of Russian and international
    loanwords: операция, инфекция, функция. After a consonant, ц and с read back
    to the same Uzbek Latin (funksiya), so a script comparison cannot tell
    "функсия" from "функция"; the Russian of the same catalogue can. A word is
    flagged when swapping that с for ц gives a stem the Russian text uses and
    the с spelling never appears in Russian (атаксия, эпилепсия, флексия and the
    native тавсия are spelt with с in both and pass).
    """
    if not isinstance(cyrillic, str):
        return []
    flagged = []
    for word in _CYRILLIC_WORD.findall(cyrillic):
        lower = word.lower()
        for match in _CONSONANT_S.finditer(lower):
            stem_end = match.end() + 1
            with_s, with_ts = lower[:stem_end], lower[: match.start()] + "ц" + lower[match.end():stem_end]
            if any(w.startswith(with_ts) for w in russian_words) and not any(w.startswith(with_s) for w in russian_words):
                flagged.append(word)
                break
    return flagged


NAME_LOCALES = ("en", "ru", "uz", "uz-Latn", "uz-Cyrl")


def name_translation_problems(names: dict | None) -> list[tuple[str, str]]:
    """(locale, kind) for an exercise name that is missing or not one text across scripts."""
    names = names if isinstance(names, dict) else {}
    problems = [
        (locale, "missing_name")
        for locale in NAME_LOCALES
        if not isinstance(names.get(locale), str) or not names[locale].strip()
    ]
    if names.get("uz") != names.get("uz-Latn"):
        problems.append(("uz", "uz_differs_from_uz_latn"))
    for kind in uzbek_parity_problems(names.get("uz-Latn"), names.get("uz-Cyrl")):
        problems.append(("uz-Cyrl" if kind == "uzbek_scripts_diverge" else "uz-Latn", kind))
    return problems


def incomplete_translations(instructions: dict | None) -> list[tuple[str, str]]:
    """(locale, kind) for every translation that drops part of the English."""
    if not isinstance(instructions, dict):
        return []
    english = instructions.get("en")
    if not isinstance(english, str) or not english.strip():
        return []
    problems = []
    for locale in TRANSLATED_INSTRUCTION_LOCALES:
        text = instructions.get(locale)
        if not isinstance(text, str) or not text.strip():
            continue
        if _TERMINAL.search(english) and not _TERMINAL.search(text):
            problems.append((locale, "truncated_instruction"))
        if sentence_count(text) < sentence_count(english):
            problems.append((locale, "dropped_sentences"))
        # Imperial doses are converted to metric, so their numbers legitimately differ.
        if not _IMPERIAL.search(english) and _numbers(english, english=True) - _numbers(text):
            problems.append((locale, "dropped_number"))
        if locale == "ru" and russian_before_reads_as_until(english, text):
            problems.append((locale, "before_reads_as_until"))
        if locale != "ru" and _SECONDS_AS_NUMBER.search(text):
            problems.append((locale, "uzbek_seconds_as_number"))
        if locale != "uz-Latn" and _LATIN_APOSTROPHE.search(text):
            problems.append((locale, "latin_apostrophe_in_cyrillic"))
    for kind in uzbek_parity_problems(instructions.get("uz-Latn"), instructions.get("uz-Cyrl")):
        problems.append(("uz-Cyrl" if kind == "uzbek_scripts_diverge" else "uz-Latn", kind))
    return problems
