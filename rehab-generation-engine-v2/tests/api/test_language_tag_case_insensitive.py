"""A language tag is a language tag whatever case it is written in.

The API declared its accepted languages as a literal list that included
``uz-cyrl`` but not ``uz-Cyrl``. BCP 47 writes a script subtag with an initial
capital, and that is exactly what a browser reports and what the frontend
sends, so every Uzbek-Cyrillic doctor got 422 VALIDATION_ERROR on submit and
could not generate a plan at all. Reproduced against the deployed API: the same
request differed only in one capital letter and returned 422 vs 202.

``PlanLanguage.from_str`` already folds case and every alias, so the literal
list was a second, wrong copy of knowledge the domain already had. These tests
pin the contract to that single source: any spelling the domain recognises is
accepted, and anything it does not is refused rather than silently treated as
Uzbek.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.api.schemas import GeneratePlanRequestDTO
from app.features.plan_generation.domain.entities import PlanLanguage

HISTORY = (
    "Synthetic adult recovering after knee surgery, walking with a frame at home. "
    "The clinician requests a rehabilitation draft for mobility and transfers; current medication details are not supplied."
)


@pytest.mark.parametrize(
    "written",
    [
        "uz-Cyrl",  # what the frontend and BCP 47 actually use
        "uz-CYRL",
        "UZ-cyrl",
        "uz-cyrl",
        "uzbek_cyrillic",
        "Uzbek Cyrillic",
    ],
)
def test_cyrillic_accepted_however_it_is_capitalised(written: str) -> None:
    dto = GeneratePlanRequestDTO(
        case_history_text=HISTORY,
        output_language=written,
        clinician_language=written,
    )
    assert PlanLanguage.from_str(dto.output_language) is PlanLanguage.UZ_CYRILLIC
    assert PlanLanguage.from_str(dto.clinician_language) is PlanLanguage.UZ_CYRILLIC


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("EN", PlanLanguage.EN),
        ("English", PlanLanguage.EN),
        ("RU", PlanLanguage.RU),
        ("Russian", PlanLanguage.RU),
        ("UZ", PlanLanguage.UZ),
        ("uz-Latn", PlanLanguage.UZ),
    ],
)
def test_every_language_accepts_its_common_spellings(
    written: str, expected: PlanLanguage
) -> None:
    dto = GeneratePlanRequestDTO(case_history_text=HISTORY, output_language=written)
    assert PlanLanguage.from_str(dto.output_language) is expected


@pytest.mark.parametrize("written", ["klingon", "en-GB-oed-nonsense", "uzz", ""])
def test_an_unknown_language_is_refused_not_silently_uzbek(written: str) -> None:
    """A typo must not quietly produce a plan in a language nobody asked for."""
    with pytest.raises(ValueError):
        GeneratePlanRequestDTO(case_history_text=HISTORY, output_language=written)


def test_language_stays_optional() -> None:
    dto = GeneratePlanRequestDTO(case_history_text=HISTORY)
    assert dto.output_language is None
    assert dto.clinician_language is None
