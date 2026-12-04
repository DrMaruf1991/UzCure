"""Registry translation is STATIC data; transliteration is not translation.

AGENT F, 2026-09-03. Two claims about the four-language behaviour of the
exercise registry, both pinned here against the shipped CSV so neither can drift
back:

  1. All four names of all 2,461 exercises are authored and stored. No model
     call at generation time translates a registry name -- and therefore no
     model call may ever be added that does. What the pipeline still does is
     round-trip the stored name through the author call: `_exercise_pool_block`
     renders the localized name into the prompt
     (`prompt_builder.py:509-561`), `name` is a REQUIRED field of every
     exercise in the author schema (`llm_functions.plan_tool_schema`), and
     `rebind_registry_exercise_names` overwrites the model's answer with the
     stored one immediately before the final gate (`use_case.py:1470`). The
     model's rendering is discarded 100% of the time for a registry exercise;
     the only thing it can still do is fail a language gate and cost a retry.

  2. Uzbek-Cyrillic is NOT derived from Uzbek-Latin. It is independently
     authored for every row, and `latin_to_cyrillic` -- the fallback that fires
     only when an authored value is missing (`registry_naming.py:62-73`) --
     disagreed with the authored value for 762 of 2,461 rows. Most of that was
     the two scripts saying different things, which v1143 removed (uz-Cyrl is now
     the same text as uz-Latn); the converter still misspells 255 of them. The mapping is
     deterministic but NOT reversible: `ts -> ц -> s` and `Ye -> Е -> E` lose
     information, so 364 of 2,461 names do not survive a Latin->Cyrillic->Latin
     round trip even after apostrophe canonicalisation.

Offline only: one CSV read and two pure functions. No provider, no network.
"""

from __future__ import annotations

import csv
import unicodedata
from pathlib import Path

import pytest

from app.core.uzbek_translit import cyrillic_to_latin, latin_to_cyrillic

_REGISTRY_CSV = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "registry-import"
    / "exercise_registry_v5_2461.csv"
)
_NAME_COLUMNS = {
    "en": "NameEN",
    "ru": "NameRU",
    "uz": "NameUZ",
    "uz-cyrl": "NameUZCyrl",
}
# The five apostrophe glyphs the Uzbek-Latin orthography and its inputs use.
_APOSTROPHES = "‘’ʻʼ'"


def _rows() -> list[dict[str, str]]:
    with _REGISTRY_CSV.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _nfc(value: str | None) -> str:
    return unicodedata.normalize("NFC", (value or "").strip())


def _canonical_apostrophes(value: str) -> str:
    for glyph in _APOSTROPHES:
        value = value.replace(glyph, "'")
    return value


# ── 1. Every translation is present, authored and distinct ─────────────────


def test_the_registry_ships_2461_rows():
    assert len(_rows()) == 2461


@pytest.mark.parametrize("language", sorted(_NAME_COLUMNS))
def test_no_name_is_missing_in_any_language(language):
    """A missing translation is the only thing that could justify a runtime call."""
    column = _NAME_COLUMNS[language]
    empty = [row["ExerciseID"] for row in _rows() if not _nfc(row[column])]
    assert empty == [], f"{language}: {len(empty)} rows without a stored name"


@pytest.mark.parametrize("language", ["ru", "uz", "uz-cyrl"])
def test_no_name_is_merely_the_english_one_copied(language):
    """Rows that are English-in-disguise would be untranslated, not translated."""
    column = _NAME_COLUMNS[language]
    same = [row["ExerciseID"] for row in _rows() if _nfc(row[column]) == _nfc(row["NameEN"])]
    assert same == [], f"{language}: {len(same)} rows still carry the English name"


def test_the_registry_has_no_instructions_column_in_any_language():
    """The one real per-language content gap for exercises.

    Names are stored four times; the patient-facing "how to perform" text is
    stored zero times, so `instructions` (and `precautions`, `progression`,
    `regression`) must be authored by the model in the target language for
    every plan. That -- not the name -- is what keeps a per-language author
    call alive for the exercise body.
    """
    header = set(_rows()[0])
    assert not {name for name in header if "instruction" in name.lower()}
    assert header == {
        "ExerciseID",
        "CanonicalName",
        "NameEN",
        "NameRU",
        "NameUZ",
        "NameUZCyrl",
        "IdentityStatus",
        "Specialty",
        "BodySystem",
        "BodyRegion",
        "Category",
        "Subcategory",
        "EvidenceLevel",
        "EvidenceSource",
        "SafetyLevel",
        "SourceFile",
    }


# ── 2. uz-Cyrl is authored, not transliterated ─────────────────────────────


def test_transliteration_disagrees_with_the_authored_cyrillic():
    """`latin_to_cyrillic(uz-Latn)` is not a substitute for the authored uz-Cyrl.

    v1143 made uz-Cyrl the same words as uz-Latn, so the remaining disagreement is
    the converter's own spelling: ц for a native т+с (ҳаракациз), с for a loanword
    ц (функсия), е for э. Measured at 255 names after v1143 (762 before, when the
    two scripts also differed in content). Pinned as a floor so a corrected row
    cannot break the build, but a silent switch to machine transliteration --
    which would drive this to 0 -- still does.
    """
    mismatches = [
        row["ExerciseID"]
        for row in _rows()
        if latin_to_cyrillic(_nfc(row["NameUZ"])) != _nfc(row["NameUZCyrl"])
    ]
    assert len(mismatches) >= 200, (
        f"only {len(mismatches)} rows differ -- has uz-Cyrl been replaced by "
        f"machine transliteration of uz-Latn?"
    )


def test_transliteration_is_deterministic():
    """Same input, same output, always -- this is why it may run server-side."""
    for row in _rows()[:200]:
        latin = _nfc(row["NameUZ"])
        assert latin_to_cyrillic(latin) == latin_to_cyrillic(latin)


def test_transliteration_is_not_reversible():
    """Deterministic, but lossy: the mapping is many-to-one.

    `ts -> ц` and `Ye -> Е` are both correct forward and both unrecoverable
    backwards, so a Cyrillic plan cannot be turned back into the Latin one and
    the two scripts cannot share a single stored string.
    """
    lossy = [
        row["ExerciseID"]
        for row in _rows()
        if _canonical_apostrophes(cyrillic_to_latin(latin_to_cyrillic(_nfc(row["NameUZ"]))))
        != _canonical_apostrophes(_nfc(row["NameUZ"]))
    ]
    assert len(lossy) >= 300, (
        f"only {len(lossy)} rows lose information on a round trip -- if this "
        f"reached 0 the mapping would be reversible and one stored script would do"
    )
    # Name the mechanism, not just the count.
    assert cyrillic_to_latin(latin_to_cyrillic("mobilizatsiya")) == "mobilizasiya"
    assert cyrillic_to_latin(latin_to_cyrillic("Yengil")) == "Engil"


# ── 3. The discarded round trip ────────────────────────────────────────────


def test_the_authored_cyrillic_name_wins_over_transliteration():
    """`registry_naming.registry_display_name` must never re-derive a stored value."""
    from app.features.plan_generation.application.registry_naming import registry_display_name

    class _Candidate:
        canonical_name = "Ankle calf raise"
        display_name_en = "Ankle Calf Raise"
        display_name_ru = "Подъём на носки"
        display_name_uz = "Tovonni koʻtarish"
        display_name_uz_latn = "Tovonni koʻtarish"
        # Authored: "Товонни кўтариш"
        display_name_uz_cyrl = "Товонни кўтариш"

    candidate = _Candidate()
    assert registry_display_name(candidate, "uz-cyrl") == candidate.display_name_uz_cyrl
    assert registry_display_name(candidate, "uz") == candidate.display_name_uz_latn
    assert registry_display_name(candidate, "ru") == candidate.display_name_ru
    assert registry_display_name(candidate, "en") == candidate.display_name_en
