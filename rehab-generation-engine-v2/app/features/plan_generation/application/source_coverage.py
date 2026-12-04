"""Did the facts keep the case's numeric sentences? A technical coverage check on
the model's own extraction, not a clinical rule: every sentence of the case history
that carries a number (a dose, a score, a date, a measurement) must be quoted by
some fact (`source_quote`), or the doctor is told how many were not.

Staging 2026-10-17 (Fable G2, four jobs): 28 of 46 current medicines and the
index scores (ASIA D, NIHSS, Berg, KOOS, GOLD) never became facts and nothing
said so; `check_readiness` passed all four. Units cover the four scripts the
engine accepts; the check carries no unit vocabulary.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

SOURCE_DOSE_SENTENCES_UNCOVERED = "source_dose_sentences_uncovered"

# A sentence with a digit: doses, scores, dates and measurements, in any script, with no unit
# vocabulary (the engine reads no language by word list: tests/independence).
_NUMERIC = re.compile(r"\d")
_SPLIT = re.compile(r"(?<=[.!?;])\s+|\n+")


def _norm(text: str) -> str:
    return " ".join(str(text or "").split()).casefold()


def dose_sentences(case_text: str) -> list[str]:
    return [s.strip() for s in _SPLIT.split(str(case_text or "")) if s.strip() and _NUMERIC.search(s)]


def uncovered_dose_sentences(case_text: str, facts: Iterable[Mapping[str, Any]]) -> list[str]:
    quotes = [_norm(f.get("source_quote")) for f in facts or () if isinstance(f, Mapping) and _norm(f.get("source_quote"))]
    out: list[str] = []
    for sentence in dose_sentences(case_text):
        n = _norm(sentence)
        if not any(q in n or n in q for q in quotes):
            out.append(sentence)
    return out


def source_coverage_findings(case_text: str, facts: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One recorded finding naming how many numeric sentences no fact quotes (a note the
    doctor reads; the engine cannot judge which of them matter clinically)."""
    missing = uncovered_dose_sentences(case_text, facts)
    if not missing:
        return []
    total = len(dose_sentences(case_text))
    return [{
        "kind": SOURCE_DOSE_SENTENCES_UNCOVERED,
        "outcome": "PROCEED",
        "decision_class": "record",
        "detail": f"{len(missing)} of {total} case sentence(s) carrying a number are quoted by no fact; the plan was built without them",
        "paths": ["case_facts"],
        "uncovered": [s[:160] for s in missing[:12]],
        "uncovered_count": len(missing),
        "dose_sentence_count": total,
    }]
