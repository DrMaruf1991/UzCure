"""Ledger C7-8: `rehab_plans.plan_text` (served by the plans list and the FHIR
CarePlan.description) was an English template in every plan language:
"<diagnosis> — N phases over W weeks", with "Rehabilitation" standing in for a
missing diagnosis."""

from __future__ import annotations

import re

import pytest

from app.features.plan_generation.infrastructure.plan_writer import _short_plan_text

_PLAN = {"plan_metadata": {"total_duration_weeks": 6}, "phases": [{}, {}, {}]}
_ENGLISH = re.compile(r"\b(?:phases?|over|weeks?|Rehabilitation)\b")


@pytest.mark.parametrize("language", ["ru", "uz", "uz-cyrl"])
def test_the_summary_carries_no_english_template_words(language):
    text = _short_plan_text(_PLAN, language)
    assert not _ENGLISH.search(text), text
    assert "3" in text and "6" in text


@pytest.mark.parametrize("language", ["ru", "uz-cyrl"])
def test_a_cyrillic_plan_summary_is_cyrillic(language):
    assert re.search(r"[\u0400-\u04FF]", _short_plan_text(_PLAN, language))


def test_english_reads_naturally_in_the_singular():
    assert _short_plan_text({"plan_metadata": {"total_duration_weeks": 1}, "phases": [{}]}, "en").endswith(
        "1 phase over 1 week"
    )
