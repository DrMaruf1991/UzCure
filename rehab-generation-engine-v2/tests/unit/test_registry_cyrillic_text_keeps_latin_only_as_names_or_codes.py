"""Ledger RG-11/OM-66 (data): Latin script inside the registry's ru and uz-Cyrl
exercise names and instructions.

Rule (the same shape rule the plan language gate applies, ledger E-F5): a Latin
token in Cyrillic-locale registry text is acceptable only as an abbreviation,
unit or code by SHAPE (SpO2, BPPV, COVID-19, 3 x 10). A prose-shaped Latin word
(an eponym, a programme or journal name, an English word) is a translation
defect. Measured on alembic/data/registry_exercise_text_v1143.json: the rows
below violated it on 2026-10-04; v1156 is their reviewed data migration (journal,
eponym and programme names translated or transliterated, nothing else changed).

This is a RATCHET: a new violation fails, and a fixed row must be removed from
the baseline (a stale entry fails too), so the count can only go down.
"""

from __future__ import annotations

import json
import pathlib

from app.features.plan_generation.infrastructure.language_check import _LATIN_WORD, _NOT_PROSE

_CATALOGUE = (
    pathlib.Path(__file__).resolve().parents[2] / "alembic" / "data" / "registry_exercise_text_v1143.json"
)
_JOURNALS = frozenset({"NEJM", "BMJ"})

# (exercise_id, field, locale) still awaiting reviewed translation. Emptied by
# v1156 (RG-11): the 14 texts measured here on 2026-10-04 were reviewed.
_BASELINE: frozenset = frozenset()
_CORRECTIONS = _CATALOGUE.parent / "registry_exercise_text_v1156_rg11.json"


def _effective_catalogue() -> dict:
    """The v1143 reviewed text with the v1156 corrections applied, as the database holds it."""
    catalogue = json.loads(_CATALOGUE.read_text(encoding="utf-8"))
    for exercise_id, fields in json.loads(_CORRECTIONS.read_text(encoding="utf-8")).items():
        for field, locales in fields.items():
            for locale, (shipped, reviewed) in locales.items():
                assert catalogue[exercise_id][field][locale] == shipped, (exercise_id, field, locale)
                catalogue[exercise_id][field][locale] = reviewed
    return catalogue


def _violations() -> set[tuple[str, str, str]]:
    catalogue = _effective_catalogue()
    found = set()
    for exercise_id, row in catalogue.items():
        for field in ("name", "instructions"):
            texts = row.get(field) or {}
            for locale in ("ru", "uz-Cyrl"):
                words = _LATIN_WORD.findall(texts.get(locale) or "")
                if any(not _NOT_PROSE.match(w) or w in _JOURNALS for w in words):
                    found.add((exercise_id, field, locale))
    return found


def test_no_new_prose_latin_in_cyrillic_registry_text():
    new = _violations() - _BASELINE
    assert not new, f"new Latin prose in Cyrillic registry text: {sorted(new)}"


def test_the_baseline_only_shrinks():
    fixed = _BASELINE - _violations()
    assert not fixed, f"fixed rows must leave the baseline: {sorted(fixed)}"
