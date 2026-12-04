"""Every doctor draft is delivered in the reader's language from its typed code.

English-master contract (clinical_master/1): one canonical English body and
four presentations. A draft's body holds only the server's typed cause, so its
presentations are that cause's reviewed copy in each language, READY with no
translation and no provider call (plan_presentations.typed_presentations). On
staging (job 05d9d0e9) they were left "not_attempted": the uz-Cyrl reader got
English, the job was stamped 'en' and the self-check failed. A new draft cause
without four-language copy fails here, not on a doctor's screen.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application import doctor_draft as dd
from app.features.plan_generation.application.plan_presentations import (
    LANGUAGES,
    TYPED_COPY_REASON,
    make_master,
    materialize_presentation,
    typed_presentations,
)
from app.features.plan_generation.domain.entities import GeneratedPlan
from app.features.plan_generation.application.review_localization import finding_detail

TYPED_CAUSES = sorted(dd.DRAFT_CAUSES - {dd.PLAN_INCOMPLETE})


def _draft_artifact(cause: str) -> dict:
    finding = {"kind": cause.lower(), "outcome": dd.DRAFT_FINDING_OUTCOME, "stage": "assess",
               "input_tokens": 300000, "limit_tokens": 272000}
    reason = finding_detail({**finding, "kind": cause}, "en")
    body = dd.empty_draft_body(verdict="insufficient_information", reason=reason, language="en")
    return {"delivery": dd.DOCTOR_DRAFT_DELIVERY, "draft": {"cause": cause}, "plan": body,
            "draft_findings": [finding]}


@pytest.mark.parametrize("cause", TYPED_CAUSES)
def test_every_draft_cause_has_reviewed_copy_in_every_language(cause):
    finding = _draft_artifact(cause)["draft_findings"][0]
    for language in LANGUAGES:
        assert finding_detail({**finding, "kind": cause}, language), (cause, language)


@pytest.mark.parametrize("cause", TYPED_CAUSES)
@pytest.mark.parametrize("requested", LANGUAGES)
def test_every_draft_cause_is_ready_in_every_language(cause, requested):
    artifact = _draft_artifact(cause)
    master = make_master(artifact["plan"])
    views = typed_presentations(master, requested, dd.typed_texts(artifact))
    assert views is not None
    assert views["requested_language"] == requested and views["displayed_language"] == requested
    finding = artifact["draft_findings"][0]
    for language in LANGUAGES:
        row = views["presentations"][language]
        assert row["state"] == "READY", (language, row)
        if language != "en":
            assert row["reason"] == TYPED_COPY_REASON
        body = materialize_presentation(master, row, expected_language=language)
        # R-L1: a uz presentation is stored with U+02BB letters (presented_text), the catalogue's
        # sentence otherwise unchanged; ru, uz-cyrl and en are the catalogue's exact text.
        from app.features.plan_generation.application.plan_presentations import presented_text

        assert body["abstention_reason"] == presented_text(finding_detail({**finding, "kind": cause}, language), language)
        # A draft is the plan contract's fail-closed shape: valid, abstaining, no phases.
        plan = GeneratedPlan.model_validate(body)
        assert body["phases"] == [] and plan.verdict.abstains
    # The master is still the master: English, unchanged.
    assert master["language"] == "en" and master["plan"]["abstention_reason"] == finding_detail(
        {**finding, "kind": cause}, "en")


def test_a_body_with_authored_text_is_not_typed():
    """A verified remainder (PLAN_INCOMPLETE) is presented like a plan, never as copy."""
    artifact = _draft_artifact(dd.SOURCE_PERMISSION)
    artifact["plan"]["plan_metadata"]["post_discharge_note"] = "Walk daily with the frame."
    master = make_master(artifact["plan"])
    assert typed_presentations(master, "uz-cyrl", dd.typed_texts(artifact)) is None
    assert dd.typed_texts({**artifact, "draft": {"cause": dd.PLAN_INCOMPLETE}}) == {}


def test_a_master_whose_english_is_not_the_typed_copy_is_not_typed():
    artifact = _draft_artifact(dd.JOB_LIMIT)
    artifact["plan"]["abstention_reason"] = "Something else entirely."
    assert typed_presentations(make_master(artifact["plan"]), "ru", dd.typed_texts(artifact)) is None
