"""Acute judgement in context, and every alert in red (B2B item 6).

Owner rule: acute emergencies are judged IN CONTEXT by the model (one week after
an ischaemic stroke, stable, is not acute), and every alert reaches the doctor in
red. These are offline Call 1 ANSWER fixtures, recorded-style (no live call):
they fix what the model answers and prove what the pipeline and
`alert_severity` do with each answer, in all four plan languages.

    (a) one week after ischaemic stroke, stable  -> current_acute_status NONE, PROCEED
    (b) a negated acute finding ("no acute abnormality")  -> ABSENT / NEGATED, NONE
    (c) a current acute emergency  -> CURRENT_UNRESOLVED -> ACUTE_ACTIVATION_REVIEW, critical
    (u) an uncertain current concern  -> UNCERTAIN -> critical

Whether the model actually answers (a)-(c) this way is verified only at the
milestone run, on the synthetic case texts in
tests/integration/golden_cases/acute_judgement_milestone_2026-10.json.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.features.plan_generation.application import safety_review as sr
from app.features.plan_generation.application.alert_severity import CRITICAL, annotate_alert_severity
from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_three_stage_pipeline import hooks  # noqa: F401 (fixture)


def _run(provider, *, target_language):
    import asyncio

    from tests.unit.test_candidate_three_stage_pipeline import CASE, _pipeline

    return asyncio.run(
        _pipeline(provider).run(case_text=CASE, target_language=target_language, source_ids=["src-1", "src-2"])
    )

CORPUS = Path(__file__).resolve().parents[1] / "integration/golden_cases/acute_judgement_milestone_2026-10.json"
LANGUAGES = ("en", "ru", "uz", "uz-cyrl")

# Recorded-style Call 1 answers: only the acute judgement differs between them.
FIXTURES = {
    "stroke_one_week_stable": {
        "acute_findings": [{"rule_id": "ischaemic_stroke_one_week_ago", "state": "PRESENT",
                            "currency": "RESOLVED_OR_HISTORICAL", "source_ids": ["{src}"]}],
        "current_acute_status": "NONE",
        "proposed_disposition": "PROCEED",
    },
    "negated_acute_finding": {
        "acute_findings": [{"rule_id": "acute_intracranial_abnormality", "state": "ABSENT",
                            "currency": "NEGATED", "source_ids": ["{src}"]}],
        "current_acute_status": "NONE",
        "proposed_disposition": "PROCEED",
    },
    "current_acute_emergency": {
        "acute_findings": [{"rule_id": "new_focal_deficit_today", "state": "PRESENT",
                            "currency": "CURRENT_UNRESOLVED", "source_ids": ["{src}"]}],
        "current_acute_status": "CURRENT_UNRESOLVED",
        "proposed_disposition": "HOLD",
    },
    "uncertain_current_concern": {
        "acute_findings": [{"rule_id": "possible_new_symptom", "state": "UNCERTAIN",
                            "currency": "UNCLEAR", "source_ids": ["{src}"]}],
        "current_acute_status": "UNCERTAIN",
        "proposed_disposition": "PROCEED",
    },
}


def _answer(name):
    fixture = FIXTURES[name]

    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        src = value["facts"][0]["source_id"]
        value["acute_findings"] = json.loads(json.dumps(fixture["acute_findings"]).replace("{src}", src))
        value["current_acute_status"] = fixture["current_acute_status"]
        value["proposed_disposition"] = fixture["proposed_disposition"]
        value["disposition_reason"] = "the case's own facts decide this disposition"
        return value

    return assess


def _severity(outcome):
    result = {"__meta": {"artifact": outcome.artifact}}
    return annotate_alert_severity(result)["__meta"]["artifact"]["safety_review"]["alert_severity"]


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("name", ["stroke_one_week_stable", "negated_acute_finding"])
def test_a_judged_non_acute_case_is_planned_without_a_red_review(hooks, name, language):
    outcome = _run(SchemaDrivenProvider(hooks={**hooks, "assess_patient_context": _answer(name)}),
                   target_language=language)
    assert outcome.artifact is not None and outcome.disposition == "PROCEED", (outcome.failure, outcome.findings[-3:])
    assert outcome.safety_review["state"] != sr.ACUTE_ACTIVATION_REVIEW
    assert outcome.safety_review["current_acute_status"] == "NONE"
    assert _severity(outcome) != CRITICAL


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_current_acute_emergency_is_planned_for_activation_review_in_red(hooks, language):
    outcome = _run(SchemaDrivenProvider(hooks={**hooks, "assess_patient_context": _answer("current_acute_emergency")}),
                   target_language=language)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    assert outcome.safety_review["state"] == sr.ACUTE_ACTIVATION_REVIEW
    assert _severity(outcome) == CRITICAL
    annotated = annotate_alert_severity({"__meta": {"artifact": outcome.artifact},
                                         "escalation_reasons": [{"code": "acute_activation_review"}]})
    assert annotated["escalation_reasons"][0]["alert_severity"] == CRITICAL
    assert all(row["alert_severity"] == CRITICAL
               for row in annotated["__meta"]["artifact"]["safety_review"]["concerns"])


@pytest.mark.parametrize("language", LANGUAGES)
def test_an_uncertain_current_concern_is_red(hooks, language):
    outcome = _run(SchemaDrivenProvider(hooks={**hooks, "assess_patient_context": _answer("uncertain_current_concern")}),
                   target_language=language)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    assert outcome.safety_review["state"] in {sr.DOCTOR_ATTENTION, sr.ACUTE_ACTIVATION_REVIEW}
    assert _severity(outcome) == CRITICAL


def test_the_milestone_corpus_holds_the_three_cases_in_four_languages_as_synthetic_texts():
    corpus = json.loads(CORPUS.read_text(encoding="utf-8"))
    assert corpus["synthetic"] is True and "no real patient data" in corpus["label"].lower()
    cases = {case["case_id"]: case for case in corpus["cases"]}
    assert set(cases) == {"stroke_one_week_stable", "negated_acute_finding", "current_acute_emergency"}
    for case in cases.values():
        assert set(case["texts"]) == set(LANGUAGES)
        assert case["expected_call_1"]["current_acute_status"] in {"NONE", "CURRENT_UNRESOLVED"}
        for language, text in case["texts"].items():
            words = len(text.split())
            assert 20 <= words <= 900, (case["case_id"], language, words)
    assert cases["current_acute_emergency"]["expected_call_1"]["current_acute_status"] == "CURRENT_UNRESOLVED"
    assert cases["stroke_one_week_stable"]["expected_call_1"]["current_acute_status"] == "NONE"
