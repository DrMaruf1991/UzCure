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

Applied to Uzbek LATIN only. Cyrillic has no such letters; English and Russian
use the apostrophe as punctuation, and a possessive is not a letter.
"""

from __future__ import annotations

import re
from typing import Any

TURNED_COMMA = "ʻ"  # oʻ gʻ
TUTUQ_BELGISI = "ʼ"  # taʼlim

_QUOTES = "'‘’"

# o/O/g/G followed by a quote is unambiguous: no English word carries "o'" or
# "g'" inside it except o'clock, which is excluded below.
_OG = re.compile(rf"([oOgG])[{_QUOTES}]")

# An English contraction or possessive. Parked before either rule runs so
# neither can reach it: "the patient's plan", "don't", "Crohn's".
# 'm is parked only after "I". Uzbek taʼm (taste) ends in the same two
# characters, and parking it unconditionally left "ta'm" uncorrected in a plan
# whose every other word had been fixed.
_ENGLISH = re.compile(
    rf"(?<=I)[{_QUOTES}](?=m(?![A-Za-z]))|[{_QUOTES}](?=(?:s|t|re|ve|ll|d)(?![A-Za-z]))"
)

# Any other quote sitting BETWEEN two letters is the tutuq belgisi.
_INNER = re.compile(rf"([A-Za-z])[{_QUOTES}](?=[A-Za-z])")

# "o'clock" is the one English word that would otherwise match the o/g rule.
_OCLOCK = re.compile(r"o[{}]clock".format(_QUOTES), re.IGNORECASE)

_PARK_ENGLISH = "␀"
_PARK_OCLOCK = "␁"

# Identifiers, addresses and verbatim provenance are not generated display
# prose. Source evidence must retain the exact bytes validated against intake.
_SKIP_KEYS = frozenset(
    {
        "url",
        "video_url",
        "thumbnail_url",
        "pmid",
        "exercise_id",
        "icd10_code",
        "code",
        "job_id",
        "plan_id",
        "id",
        "evidence_pmids",
        "dose_times",
        "source_quote",
        "source_text",
    }
)


def normalise_uzbek_latin(text: str | None) -> str | None:
    """Rewrite apostrophes that are standing in for Uzbek letters."""
    if not text or not isinstance(text, str):
        return text
    if not any(q in text for q in _QUOTES):
        return text

    parked = _OCLOCK.sub(lambda m: m.group(0)[0] + _PARK_OCLOCK + m.group(0)[2:], text)
    parked = _ENGLISH.sub(_PARK_ENGLISH, parked)
    parked = _OG.sub(lambda m: m.group(1) + TURNED_COMMA, parked)
    parked = _INNER.sub(lambda m: m.group(1) + TUTUQ_BELGISI, parked)
    return parked.replace(_PARK_ENGLISH, "'").replace(_PARK_OCLOCK, "'")


def normalise_uzbek_latin_tree(value: Any, key: str | None = None) -> Any:
    """Every string in a nested plan structure, corrected.

    Returns a new structure; the input is never mutated, because the caller may
    still need the model's raw reply for the audit ledger.
    """
    if isinstance(value, str):
        return value if key in _SKIP_KEYS else normalise_uzbek_latin(value)
    if isinstance(value, dict):
        return {k: normalise_uzbek_latin_tree(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [normalise_uzbek_latin_tree(v, key) for v in value]
    return value
