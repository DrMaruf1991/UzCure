"""B2B-6 (offline half): the acute judgement is the model's, in context, and it
reaches the doctor's own payload in red.

tests/unit/test_acute_judgement_fixtures_reach_the_doctor.py proves what the
pipeline does with each recorded-style Call 1 answer, and annotates severity on
a hand-built result. Two offline links were not proven:

1. RED IN THE PAYLOAD THE DOCTOR READS. The answer is run through the pipeline,
   the runner (to_generation_outcome), the worker's stored result
   (_outcome_to_result) and the one doctor-facing read projection
   (routes.operator_free_result, used by the poll, /jobs/{id}/original and
   /plans/{id}/full). The acute review, its concerns and its escalation must be
   `critical` there, in every plan language; a judged non-acute case must not be.

2. CONTEXT, NOT A TIME RULE. The server must not decide acuteness from the
   text (an elapsed time, a word): only Call 1's judgement decides it. Each
   synthetic milestone case text, in all four languages, is run with an answer
   that CONTRADICTS what its text describes: the state follows the answer every
   time, so no code reads the text's time or wording to override the model.

What stays open is only the live half: whether the model, given those texts,
answers as the milestone corpus expects (one paid milestone run).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from app.features.plan_generation.application import safety_review as sr
from app.features.plan_generation.application.alert_severity import CRITICAL
from app.features.plan_generation.application.candidate_runner import to_generation_outcome
from app.features.plan_generation.jobs.worker import _outcome_to_result
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_acute_judgement_fixtures_reach_the_doctor import CORPUS, LANGUAGES, _answer
from tests.unit.test_candidate_three_stage_pipeline import hooks  # noqa: F401 (fixture)


def _run(hooks, answer: str, *, language: str, case: str | None = None):
    from tests.unit.test_candidate_three_stage_pipeline import CASE, _pipeline

    provider = SchemaDrivenProvider(hooks={**hooks, "assess_patient_context": _answer(answer)})
    return asyncio.run(
        _pipeline(provider).run(case_text=case or CASE, target_language=language, source_ids=["src-1", "src-2"])
    )


def _doctor_payload(outcome, language: str) -> dict:
    from app.features.plan_generation.api.routes import operator_free_result

    return operator_free_result(_outcome_to_result(to_generation_outcome(outcome, language)))


def _review(payload: dict) -> dict:
    return payload["__meta"]["artifact"]["safety_review"]


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_current_acute_emergency_is_red_in_the_payload_the_doctor_reads(hooks, language):
    outcome = _run(hooks, "current_acute_emergency", language=language)
    payload = _doctor_payload(outcome, language)
    review = _review(payload)
    assert review["state"] == sr.ACUTE_ACTIVATION_REVIEW
    assert review["alert_severity"] == CRITICAL
    assert review["concerns"] and all(row["alert_severity"] == CRITICAL for row in review["concerns"])
    acute = [row for row in payload.get("escalation_reasons") or [] if row.get("code") == "acute_activation_review"]
    assert acute and all(row["alert_severity"] == CRITICAL for row in acute), payload.get("escalation_reasons")


@pytest.mark.parametrize("language", LANGUAGES)
def test_an_uncertain_current_concern_is_red_in_the_payload(hooks, language):
    payload = _doctor_payload(_run(hooks, "uncertain_current_concern", language=language), language)
    assert _review(payload)["alert_severity"] == CRITICAL


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("answer", ["stroke_one_week_stable", "negated_acute_finding"])
def test_a_judged_non_acute_case_is_not_red_in_the_payload(hooks, answer, language):
    payload = _doctor_payload(_run(hooks, answer, language=language), language)
    review = _review(payload)
    assert review["state"] != sr.ACUTE_ACTIVATION_REVIEW
    assert review["alert_severity"] != CRITICAL
    assert not [row for row in payload.get("escalation_reasons") or [] if row.get("code") == "acute_activation_review"]


def _corpus() -> dict[str, dict]:
    return {case["case_id"]: case for case in json.loads(CORPUS.read_text(encoding="utf-8"))["cases"]}


# Each milestone text paired with the answer its own wording does NOT describe.
CONTRADICTING = {
    "stroke_one_week_stable": "current_acute_emergency",
    "negated_acute_finding": "current_acute_emergency",
    "current_acute_emergency": "stroke_one_week_stable",
}


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("case_id", sorted(CONTRADICTING))
def test_the_judgement_follows_call_one_never_the_texts_time_or_wording(hooks, case_id, language):
    text = _corpus()[case_id]["texts"][language]
    answer = CONTRADICTING[case_id]
    outcome = _run(hooks, answer, language=language, case=text)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    review = _review(_doctor_payload(outcome, language))
    if answer == "current_acute_emergency":
        assert review["state"] == sr.ACUTE_ACTIVATION_REVIEW and review["alert_severity"] == CRITICAL
    else:
        assert review["state"] != sr.ACUTE_ACTIVATION_REVIEW and review["alert_severity"] != CRITICAL
        assert review["current_acute_status"] == "NONE"
