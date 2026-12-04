"""Uzbek Latin letters, written as letters.

Uzbek Latin spells oʻ and gʻ with U+02BB (modifier letter turned comma) and the
tutuq belgisi with U+02BC (modifier letter apostrophe). Neither is an apostrophe,
and both are visually near-identical to one, which is exactly why this is
normalised rather than reviewed.

Measured on four plans from the deployed system: 288, 316, 254 and 305 ASCII
apostrophes each, and ZERO correct letters. Every one is clinical text a doctor
and a patient read — exercise names, dosing instructions, stop criteria. The
product's own interface was corrected to U+02BB/U+02BC, so the plan body
disagreed with the screen around it, and a search for a word found one spelling
or the other.

Prompting is the wrong instrument: it is probabilistic, it costs tokens on every
call, and the result would still have to be checked. This is deterministic, free
and verifiable, and it rewrites characters only — never clinical meaning.

Applied to Uzbek LATIN only. Cyrillic has no such letters. Spans the author
declared as published Latin (`untranslated_terms`) keep their bytes.
"""

from __future__ import annotations

import re
from typing import Any

TURNED_COMMA = "ʻ"  # oʻ gʻ
TUTUQ_BELGISI = "ʼ"  # taʼlim

_QUOTES = "'‘’"
# Characters that stand in for ʻ/ʼ in the wild: the three quotes, the backtick
# (which exercise_locale already reports as a defect), and for oʻ/gʻ the
# tutuq belgisi U+02BC typed in place of the turned comma.
_STAND_INS = _QUOTES + "`"
_LETTER_STAND_INS = _STAND_INS + TUTUQ_BELGISI

# o/O/g/G followed by a quote is unambiguous: no English word carries "o'" or
# "g'" inside it except o'clock, which is excluded below.
_OG = re.compile(rf"([oOgG])[{_LETTER_STAND_INS}]")

# An eponym: one capital letter, an apostrophe, then a capitalised name
# (O'Brien, D'Amico, O'Connor). Uzbek never capitalises the letter after oʻ/gʻ
# or a tutuq inside a word unless the whole word is upper case (OʻZBEKISTON),
# which this shape excludes by requiring a lowercase letter next.
_EPONYM = re.compile(rf"(?<![A-Za-z])([A-Z])[{_QUOTES}](?=[A-Z][a-z])")

# WHAT STAYS AS PUBLISHED IS DECLARED, NOT GUESSED. An English contraction
# table (s|t|re|ve|ll|d after a quote) used to decide which apostrophes were
# English; that is a word list reading plan text (owner spec 2026-10-04,
# NEW-orthography-english). The author already declares every term it left in
# its published Latin form (`untranslated_terms`: guideline titles, instrument
# and brand names); exactly those spans keep their bytes. Any other quote is
# an Uzbek letter stand-in, and a quote character standing between letters
# in undeclared prose becomes the tutuq belgisi, which is visually the same
# mark.

# Any other quote sitting BETWEEN two letters is the tutuq belgisi.
_INNER = re.compile(rf"([A-Za-z])[{_STAND_INS}](?=[A-Za-z])")

# "o'clock" is the one English word that would otherwise match the o/g rule.
_OCLOCK = re.compile(r"o[{}]clock".format(_QUOTES), re.IGNORECASE)

_PARK_DECLARED = "␀"
_PARK_OCLOCK = "␁"
_PARK_EPONYM = "␂"

# Identifiers, addresses and verbatim provenance are not generated display
# prose. Source evidence must retain the exact bytes validated against intake.
_SKIP_KEYS = frozenset(
    {
        "url",
        "video_url",
        "thumbnail_url",
        "pmid",
        "exercise_id",
        "need_id",
        "icd10_code",
        "code",
        "job_id",
        "plan_id",
        "id",
        "evidence_pmids",
        "dose_times",
        "source_quote",
        "source_text",
        # The author's own declaration of what stays as published.
        "untranslated_terms",
    }
)


def normalise_uzbek_latin(text: str | None, keep: tuple[str, ...] = ()) -> str | None:
    """Rewrite apostrophes that are standing in for Uzbek letters.

    `keep`: exact spans declared as published Latin (the plan's
    `untranslated_terms`); each occurrence keeps its bytes.
    """
    if not text or not isinstance(text, str):
        return text
    if not any(q in text for q in _LETTER_STAND_INS):
        return text

    eponyms: list[str] = []
    declared: list[str] = []

    def _park_eponym(match: "re.Match[str]") -> str:
        eponyms.append(match.group(0)[1])
        return match.group(1) + _PARK_EPONYM

    parked = text
    for term in keep:
        if term and term in parked:
            while term in parked:
                declared.append(term)
                parked = parked.replace(term, _PARK_DECLARED, 1)
    parked = _OCLOCK.sub(lambda m: m.group(0)[0] + _PARK_OCLOCK + m.group(0)[2:], parked)
    parked = _EPONYM.sub(_park_eponym, parked)
    parked = _OG.sub(lambda m: m.group(1) + TURNED_COMMA, parked)
    parked = _INNER.sub(lambda m: m.group(1) + TUTUQ_BELGISI, parked)
    for mark in eponyms:
        parked = parked.replace(_PARK_EPONYM, mark, 1)
    parked = parked.replace(_PARK_OCLOCK, "'")
    for term in declared:
        parked = parked.replace(_PARK_DECLARED, term, 1)
    return parked


def _declared_terms(value: Any) -> set[str]:
    """Every `untranslated_terms` entry anywhere in the structure."""
    found: set[str] = set()
    if isinstance(value, dict):
        for k, v in value.items():
            if k == "untranslated_terms" and isinstance(v, list):
                found.update(t for t in v if isinstance(t, str) and t.strip())
            else:
                found |= _declared_terms(v)
    elif isinstance(value, list):
        for v in value:
            found |= _declared_terms(v)
    return found


def normalise_uzbek_latin_tree(
    value: Any, key: str | None = None, *, keep: tuple[str, ...] | None = None
) -> Any:
    """Every string in a nested plan structure, corrected.

    Returns a new structure; the input is never mutated, because the caller may
    still need the model's raw reply for the audit ledger. Terms the structure
    itself declares in `untranslated_terms` keep their published bytes.
    """
    if keep is None:
        keep = tuple(sorted(_declared_terms(value), key=len, reverse=True))
    if isinstance(value, str):
        return value if key in _SKIP_KEYS else normalise_uzbek_latin(value, keep)
    if isinstance(value, dict):
        # A finding subject whose `subject_source` is "case" is the doctor's
        # own words, declared verbatim (entities.PlanFinding), exactly like
        # source_quote: its bytes are provenance, not generated prose.
        verbatim = {"subject"} if value.get("subject_source") == "case" else set()
        return {
            k: v if k in verbatim else normalise_uzbek_latin_tree(v, k, keep=keep)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [normalise_uzbek_latin_tree(v, key, keep=keep) for v in value]
    return value
