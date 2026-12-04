"""The language check reads the plan's prose, not its bibliography.

Staging job 80bcda3f (Uzbek Cyrillic, build 1ca3a3a, 2026-09-06) produced a
correct Cyrillic plan and then reported `language_inconsistent` about itself,
naming "exercise" and "update". Both words came from one registry-bound field:

    "AHA/ASA 2016 (Winstein); Billinger 2019 exercise update"

a citation `bind_media` copies verbatim out of the exercise registry. These
tests hold both halves of the rule: a citation is never scored, and a real
English sentence in a Cyrillic plan still is.
"""

from __future__ import annotations

from app.features.plan_generation.infrastructure.language_check import (
    foreign_prose_words,
    walk_prose_fields,
)
from app.features.plan_generation.domain.entities import PlanLanguage

CITATION = "AHA/ASA 2016 (Winstein); Billinger 2019 exercise update"


def collect_human_text(plan: dict) -> list[str]:
    """The prose the language checks read. The word-list detector's own walker
    went with it (audit X1-X3); this is the production walker."""
    return [value for _, value in walk_prose_fields(plan)]


def _plan(**exercise) -> dict:
    return {
        "phases": [
            {
                "name": "Биринчи босқич",
                "exercises": [{"name": "Юриш машқи", **exercise}],
            }
        ]
    }


def test_the_registry_citation_is_not_collected_as_prose():
    prose = collect_human_text(_plan(evidence_source=CITATION, evidence_level="Class I, Level A"))
    assert CITATION not in prose
    assert "Class I, Level A" not in prose


def test_the_citation_no_longer_fails_a_correct_cyrillic_plan():
    plan = _plan(evidence_source=CITATION, evidence_level="Class I, Level A")
    prose = " ".join(collect_human_text(plan))
    assert foreign_prose_words(prose, PlanLanguage.UZ_CYRILLIC) == []


def test_a_real_english_sentence_in_a_cyrillic_plan_still_trips_it():
    plan = _plan(
        evidence_source=CITATION,
        instructions="Perform the reassessment and update the walking distance each week",
    )
    prose = " ".join(collect_human_text(plan))
    assert foreign_prose_words(prose, PlanLanguage.UZ_CYRILLIC)


def test_the_cyrillic_prose_of_the_plan_is_still_read():
    plan = _plan(evidence_source=CITATION, instructions="Ҳар куни йигирма дақиқа юринг")
    assert "Ҳар куни йигирма дақиқа юринг" in collect_human_text(plan)
