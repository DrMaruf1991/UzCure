"""A stopped or held draft keeps the condition the run had already assessed (NEW-1).

Staging job bbc6df55 (2026-10-10, audit E-12/E-13): ASSESS completed with 42 accepted facts,
retrieval stopped (SOURCE_PERMISSION_REQUIRED), and the served draft had
`plan_metadata.diagnosis_short == ""`: doctor_draft.empty_draft_body wrote an empty
plan_metadata for every stop, so the doctor's review showed no condition at all.

Invariant: a draft whose run assessed the index condition names it, in the case's own
documented words (the verbatim source quotes of the facts ASSESS classified as
`index_condition`, never a server sentence and never a keyword reading); a privacy stop
projects no assessment content, so it names none.
"""
from __future__ import annotations

import pytest

from app.features.plan_generation.application import doctor_draft as dd
from app.features.plan_generation.application.pipeline.outcome import CandidateOutcome

FACTS = [
    {"fact_id": "fact-01", "category": "index_condition", "source_quote": "Left total knee arthroplasty on 2026-09-30."},
    {"fact_id": "fact-02", "category": "comorbidity", "source_quote": "Type 2 diabetes."},
    {"fact_id": "fact-03", "category": "index_condition", "source_quote": "Stiffness limits flexion to 80 degrees."},
    {"fact_id": "fact-04", "category": "index_condition", "source_quote": "Left total knee arthroplasty on 2026-09-30."},
]


def _draft(monkeypatch, cause, **outcome):
    monkeypatch.setattr(dd, "draft_cause", lambda o: cause)
    stopped = CandidateOutcome(disposition="TECHNICAL_FAILURE", artifact=None, failure="invalid_json", **outcome)
    return dd.deliver_stop_as_draft(
        stopped, target_language="ru", subject={"job_id": "j"}, policy_version="v", policy_hash="h",
    ).artifact


@pytest.mark.parametrize("cause", sorted(set(dd.DRAFT_CAUSES)))
def test_every_stop_names_the_assessed_condition(monkeypatch, cause):
    artifact = _draft(monkeypatch, cause, case_facts=list(FACTS))
    assert artifact["plan"]["plan_metadata"]["diagnosis_short"] == (
        "Left total knee arthroplasty on 2026-09-30.; Stiffness limits flexion to 80 degrees."
    ), cause
    assert artifact["draft_case_facts"] == FACTS


def test_a_stop_before_any_assessment_names_nothing(monkeypatch):
    artifact = _draft(monkeypatch, dd.SERVICE_FAULT, case_facts=[])
    assert artifact["plan"]["plan_metadata"]["diagnosis_short"] == ""


def test_a_privacy_stop_projects_no_condition(monkeypatch):
    monkeypatch.setattr(dd, "_is_privacy_stop", lambda outcome: True)
    artifact = _draft(monkeypatch, dd.PRIVACY_WITHHELD, case_facts=list(FACTS))
    assert artifact["plan"]["plan_metadata"]["diagnosis_short"] == ""
    assert artifact["draft_case_facts"] == []


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-cyrl"])
def test_the_documented_condition_never_changes_how_the_draft_is_presented(monkeypatch, language):
    """A draft never buys a presentation call. The condition is the case's record, shown as
    written in every locale: the draft's presentations are exactly those of the same stop
    without it (typed copy READY where it was), never pushed out of typed copy."""
    from app.features.plan_generation.application.plan_presentations import (
        LANGUAGES, make_master, typed_presentations,
    )

    def presented(facts):
        monkeypatch.setattr(dd, "draft_cause", lambda o: dd.SERVICE_FAULT)
        stopped = CandidateOutcome(disposition="TECHNICAL_FAILURE", artifact=None, failure="invalid_json",
                                   case_facts=list(facts))
        artifact = dd.deliver_stop_as_draft(
            stopped, target_language=language, subject={"job_id": "j"}, policy_version="v", policy_hash="h",
        ).artifact
        views = typed_presentations(make_master(artifact["plan"], []), language, dd.typed_texts(artifact))
        return artifact, views

    _, without = presented([])
    artifact, with_condition = presented(FACTS)
    assert (with_condition is None) == (without is None), language
    if with_condition is not None:
        for lang in LANGUAGES:
            assert with_condition["presentations"][lang]["state"] == without["presentations"][lang]["state"]
            if lang != "en" and with_condition["presentations"][lang]["state"] == "READY":
                assert with_condition["presentations"][lang]["text_by_path"]["plan_metadata.diagnosis_short"] == (
                    artifact["plan"]["plan_metadata"]["diagnosis_short"])
