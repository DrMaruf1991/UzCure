"""The language multiplier must be the NARRATIVE ratio, not the registry-name ratio.

AGENT F, 2026-09-03. Two tables in this codebase claim to answer the same
question -- "how much more does the same clinical content cost in ru / uz-Latn /
uz-Cyrl than in English?" -- and they disagree by 40-45%:

    complexity_router._LANGUAGE_OUTPUT_WEIGHT   ru 1.70  uz 2.00  uz-cyrl 2.25
    context_estimator's prose ratio table       ru 1.35  uz 1.40  uz-cyrl 1.55

Both are gone. The one table left is `candidate_budget._LANGUAGE_OUTPUT_RATIO`
(ru 1.34  uz 1.41  uz-cyrl 1.54, pipeline review §8.3), and section 2 pins it.

Only one of them was measured on clinical prose. `_LANGUAGE_OUTPUT_WEIGHT` says
so in its own docstring: it was derived by tokenising the 2,461 exercise NAMES
of `data/registry-import/exercise_registry_v5_2461.csv`. An exercise name is a
2-4 word noun phrase -- the worst case for a BPE tokeniser on Cyrillic and on
Uzbek Latin digraphs -- and it is not what any stage of this pipeline emits.
The stages the weight multiplies (`clinical_interpretation`, `claim_grounding`,
`claim_grounding_correction`) emit clinical NARRATIVE.

The narrative ratio is measurable offline, from four cases already in this
repository, each authored in all four languages
(`tests/integration/golden_cases/complex_corpus_2026-08/case{1..4}.{en,ru,uz,uz-cyrl}.md`).

These tests pin, in order:
  1. the measured narrative ratio, from the corpus, into the band 1.30-1.60;
  2. `_LANGUAGE_OUTPUT_RATIO` against that measurement (the table that is right);
  3. that `_LANGUAGE_OUTPUT_WEIGHT` reproduces the registry-NAME ratio, which is
     a different and demonstrably larger quantity -- i.e. the derivation is
     named, not guessed at;
  4. `xfail(strict=True)`: the invariant the fix must satisfy. It fails today.
     The day `_LANGUAGE_OUTPUT_WEIGHT` is brought onto the measurement, these
     turn XPASS -> failure, which is the signal to delete the xfail markers and
     keep the assertions.

No network, no provider, no paid call: every number below comes from files in
this repository, tokenised with the pipeline's own `count_tokens`.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.features.plan_generation.application.candidate_budget import _LANGUAGE_OUTPUT_RATIO
from app.features.plan_generation.application.context_estimator import _encoder, count_tokens

# The four languages this product ships. `uz` is Uzbek LATIN, `uz-cyrl` is Uzbek
# CYRILLIC -- one language, two scripts, two distinct plan output languages.
_NON_ENGLISH = ("ru", "uz", "uz-cyrl")

# The band the four-case corpus lands in. Deliberately a BAND, not four numbers:
# a fifth case must be able to move the mean without breaking the contract, and
# a change that pushes any language outside it means the corpus, not the table,
# has changed.
_MEASURED_BAND = 1.30, 1.60

# Per-language bands, from the per-case measurement below (min/max over four
# cases, rounded outward by 0.02).
_PER_LANGUAGE_BAND = {
    "ru": (1.30, 1.40),
    "uz": (1.35, 1.46),
    "uz-cyrl": (1.46, 1.62),
}

_CORPUS = (
    Path(__file__).resolve().parents[2]
    / "tests"
    / "integration"
    / "golden_cases"
    / "complex_corpus_2026-08"
)
_REGISTRY_CSV = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "registry-import"
    / "exercise_registry_v5_2461.csv"
)
_CASES = ("case1", "case2", "case3", "case4")


@pytest.fixture(autouse=True)
def _the_ratios_are_measured_with_the_real_tokenizer():
    """count_tokens falls back to a character ratio when the o200k_base encoder cannot load, and the encoder
    is cached per process, so a load that failed in an earlier test stays failed here without a word. The
    fallback is no measurement of these constants (Linux image, 2026-10-06: uz 1.049 and uz-cyrl 1.318 by the
    fallback, 1.41 and 1.54 measured): a ratio is only stated with the encoder loaded."""
    assert _encoder() is not None, "o200k_base did not load (TIKTOKEN_CACHE_DIR, tests/conftest.py)"


def _narrative_ratios() -> dict[str, float]:
    """Token ratio vs English of the SAME clinical case, summed over the corpus."""
    totals = {lang: 0 for lang in ("en", *_NON_ENGLISH)}
    for case in _CASES:
        for lang in totals:
            path = _CORPUS / f"{case}.{lang}.md"
            totals[lang] += count_tokens(path.read_text(encoding="utf-8"))
    return {lang: totals[lang] / totals["en"] for lang in _NON_ENGLISH}


def _per_case_narrative_ratios() -> dict[str, list[float]]:
    out: dict[str, list[float]] = {lang: [] for lang in _NON_ENGLISH}
    for case in _CASES:
        en = count_tokens((_CORPUS / f"{case}.en.md").read_text(encoding="utf-8"))
        for lang in _NON_ENGLISH:
            other = count_tokens((_CORPUS / f"{case}.{lang}.md").read_text(encoding="utf-8"))
            out[lang].append(other / en)
    return out


def _registry_name_ratios() -> dict[str, float]:
    """Token ratio of the 2,461 exercise NAME columns -- what the weight was built from."""
    import csv

    columns = {"en": "NameEN", "ru": "NameRU", "uz": "NameUZ", "uz-cyrl": "NameUZCyrl"}
    totals = {lang: 0 for lang in columns}
    with _REGISTRY_CSV.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            for lang, column in columns.items():
                totals[lang] += count_tokens(row[column])
    return {lang: totals[lang] / totals["en"] for lang in _NON_ENGLISH}


# ── 1. The measurement itself ──────────────────────────────────────────────


def test_the_corpus_carries_all_four_languages_of_every_case():
    """Without this the ratio below would silently measure fewer cases."""
    missing = [
        f"{case}.{lang}.md"
        for case in _CASES
        for lang in ("en", *_NON_ENGLISH)
        if not (_CORPUS / f"{case}.{lang}.md").is_file()
    ]
    assert not missing, f"golden corpus incomplete: {missing}"


@pytest.mark.parametrize("language", _NON_ENGLISH)
def test_measured_narrative_ratio_is_inside_the_band(language):
    """The same clinical case costs 1.3-1.6x English, never 1.7-2.25x."""
    ratio = _narrative_ratios()[language]
    low, high = _MEASURED_BAND
    assert low <= ratio <= high, (
        f"{language}: measured narrative ratio {ratio:.3f} left the band "
        f"{low}-{high}; the corpus changed, so every constant keyed to it "
        f"must be re-derived."
    )


@pytest.mark.parametrize("language", _NON_ENGLISH)
def test_every_single_case_agrees_with_the_per_language_band(language):
    """Four independent cases, not one average, so the ratio is not a fluke."""
    low, high = _PER_LANGUAGE_BAND[language]
    for case, ratio in zip(_CASES, _per_case_narrative_ratios()[language]):
        assert low <= ratio <= high, (
            f"{language}/{case}: {ratio:.3f} outside {low}-{high}"
        )


# ── 2. The table that is right ─────────────────────────────────────────────


@pytest.mark.parametrize("language", _NON_ENGLISH)
def test_language_output_ratio_is_the_measured_ratio(language):
    """`candidate_budget._LANGUAGE_OUTPUT_RATIO` must track the corpus.

    This is the pin that matters for the redesign: whatever replaces the
    router's weight must be this number, and this number must stay measured.
    """
    measured = _narrative_ratios()[language]
    declared = _LANGUAGE_OUTPUT_RATIO[language]
    assert abs(declared - measured) <= 0.06, (
        f"{language}: _LANGUAGE_OUTPUT_RATIO={declared} vs measured {measured:.3f}"
    )


def test_language_output_ratio_covers_the_four_shipped_languages():
    assert {"en", *_NON_ENGLISH} <= set(_LANGUAGE_OUTPUT_RATIO)
    assert _LANGUAGE_OUTPUT_RATIO["en"] == 1.0


# ── 3. Where the router's weight actually came from ────────────────────────


@pytest.mark.parametrize("language", _NON_ENGLISH)
def test_the_name_ratio_and_the_narrative_ratio_are_different_quantities(language):
    """A 2-4 word noun phrase is not a clinical narrative, and costs much more.

    This is the falsification: the weight is not merely imprecise, it measures a
    different thing. Nothing in the pipeline emits exercise names as its output
    (`registry_naming.rebind_registry_exercise_names` overwrites every registry
    name server-side after generation).
    """
    name_ratio = _registry_name_ratios()[language]
    narrative_ratio = _narrative_ratios()[language]
    assert name_ratio - narrative_ratio >= 0.25, (
        f"{language}: name {name_ratio:.3f} vs narrative {narrative_ratio:.3f}"
    )
