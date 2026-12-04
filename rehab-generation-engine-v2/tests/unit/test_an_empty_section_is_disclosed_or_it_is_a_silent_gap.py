"""A clinical section that is empty and undisclosed is a gap nobody is told about.

Production job 28bcc48c (Uzbek Latin, build 059e3007, 2026-09-07) delivered a
plan for a chronic post-stroke patient on five medications, with hypertension
and type 2 diabetes, in which two clinical sections were EMPTY and absent from
`omitted_sections`, as was `claim_provenance`.

`omitted_sections` carried four disclosures — a nutrition plan, supplements, a
drug-interaction recommendation and an orthosis — so the author discloses when
it decides to omit. Nothing checks the sections it simply never filled, and
`reassessment` was empty for a DIFFERENT and recorded reason (verification
withheld it), which is exactly why the two cases must be distinguishable on the
record instead of both reading as blank.

The two sections of that job were retired on 2026-10-01 (owner decision); the
rule is pinned here on the sections that remain. The server does not decide
what belongs in a section. It decides that a section which ends up empty is
either explained by a withhold, disclosed as an omission, or disclosed here as
neither.
"""

from __future__ import annotations

from app.features.plan_generation.application.candidate_pipeline import (
    undisclosed_empty_sections,
)


def _plan(**over):
    base = {
        "phases": [{"phase_name": "x", "goal": "y", "exercises": [{"name": "z"}]}],
        # Plan-level goals are a disclosable section too (CB§12).
        "goals": [{"goal": "g"}],
        "safety_alerts": ["a"],
        "medication_schedule": [{"medication": "m"}],
        "diet_plan": {"recommended_foods": ["x"]},
        "drug_interactions": [],
        "omitted_sections": [],
        "reassessment": [],
    }
    base.update(over)
    return base


def test_an_empty_undisclosed_section_is_found():
    gaps = undisclosed_empty_sections(_plan(), withheld_paths=[])
    assert "drug_interactions" in gaps
    assert "reassessment" in gaps


def test_a_retired_section_is_never_reported_as_a_gap():
    """The plan no longer has these sections; an empty one is not a gap."""
    gaps = undisclosed_empty_sections(
        _plan(monitoring_parameters=[], pre_clearance_criteria=[], emergency_stop_criteria=[]),
        withheld_paths=[],
    )
    assert not {"monitoring_parameters", "pre_clearance_criteria", "emergency_stop_criteria"} & set(gaps)


def test_a_section_the_author_disclosed_is_not_a_gap():
    gaps = undisclosed_empty_sections(
        _plan(omitted_sections=[{"section": "drug_interactions", "reason": "none recorded"}]),
        withheld_paths=[],
    )
    assert "drug_interactions" not in gaps


def test_localized_omission_is_bound_to_its_schema_identity():
    gaps = undisclosed_empty_sections(
        _plan(omitted_sections=[{"section": "Лекарственные взаимодействия",
            "section_keys": ["drug_interactions"], "reason": "Взаимодействия не выявлены."}]),
        withheld_paths=[],
    )
    assert "drug_interactions" not in gaps
    assert "reassessment" in gaps


def test_omission_schema_keys_are_not_mistaken_for_prose():
    """The machine keys of an omission are never presented prose (nothing translates them)."""
    from app.features.plan_generation.infrastructure.language_check import walk_prose_fields
    plan = {"omitted_sections": [{"section": "Контроль", "reason": "Пороги не указаны.",
                                 "section_keys": ["drug_interactions"]}]}
    assert not [path for path, _ in walk_prose_fields(plan) if "section_keys" in path]


def test_a_section_verification_withheld_is_not_a_gap():
    """`reassessment` was empty on the same job for a recorded reason. The two
    must not read the same."""
    gaps = undisclosed_empty_sections(_plan(), withheld_paths=["reassessment"])
    assert "reassessment" not in gaps


def test_a_filled_section_is_never_a_gap():
    gaps = undisclosed_empty_sections(
        _plan(drug_interactions=[{"title": "none identified"}]), withheld_paths=[]
    )
    assert "drug_interactions" not in gaps


def test_it_reports_nothing_when_every_section_is_filled_or_disclosed():
    """A plan that fills what it can and discloses what it did not is clean. The
    rule is uniform: if a section ended up empty, say so. Deciding WHICH empty
    sections deserve a disclosure would be clinical judgement."""
    plan = _plan(
        reassessment=["week 4"],
        diet_plan={"recommended_foods": ["x"]},
        drug_interactions=[{"title": "none identified"}],
    )
    assert undisclosed_empty_sections(plan, withheld_paths=[]) == []


def test_it_names_no_clinical_content_of_its_own():
    """It decides that an empty section must be explained, never what belongs in
    one."""
    import inspect

    # The CODE, not the docstring: the docstring cites the production job this
    # came from, and that citation naturally names a stroke.
    source = inspect.getsource(undisclosed_empty_sections)
    body = source.split('"""')[-1]
    for word in ("blood pressure", "glucose", "stroke", "mmHg", "weight", "diabet"):
        assert word.lower() not in body.lower(), word
