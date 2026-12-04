"""What each patient-label decision sends to the three provider calls, in four languages.

The contract: a line the de-identifier cannot split is sent only after the
doctor decides it. "release" means the doctor confirms the exact line holds no
identifier, and it is then sent as written; "withhold" sends what main sent. These
tests drive the real CandidatePipeline with a recording provider and assert on
the text each call received, so they also pin what the contract does NOT do:

  * a release is the doctor's attestation. A line that still holds a name is
    sent with the name (test_a_mistaken_release_sends_the_name_and_is_recorded).
  * detection starts from a recognised patient label. If the label is changed
    to a form it does not recognise or removed, the line is not detected at all
    and is treated exactly as main treats it: unlabelled text is not redacted.
    These tests assert that equality; they do not claim the case is caught.

All text is synthetic.
"""
from __future__ import annotations

import asyncio
import json

import pytest

from app.core.config import settings
from app.core.phi_deid import deidentify
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.domain.patient_label_ambiguity import (
    PatientLabelAmbiguous,
    ambiguous_label_keys,
    require_resolved,
)
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.unit.test_authoritative_sources_survive_selective_assessment import BASE, RecordingProvider

STAGES = ["assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"]

CASES = {
    "en": dict(
        named="Patient: Jane Smith, 64-year-old woman, apixaban 5 mg twice daily.",
        clean="Patient: 64-year-old woman, apixaban 5 mg twice daily.",
        unlabelled="64-year-old woman Jane Smith, apixaban 5 mg twice daily.",
        altered="Pt: Jane Smith, 64-year-old woman, apixaban 5 mg twice daily.",
        contact="Patient: 64-year-old woman, apixaban 5 mg, phone +998 90 123 45 67, jane@example.com",
        name="Smith", clinical="apixaban 5 mg",
    ),
    "ru": dict(
        named="Пациент: Иванова Анна, женщина 64 лет, апиксабан 5 мг дважды в день.",
        clean="Пациент: женщина 64 лет, апиксабан 5 мг дважды в день.",
        unlabelled="Женщина 64 лет Иванова Анна, апиксабан 5 мг дважды в день.",
        altered="Пац.: Иванова Анна, женщина 64 лет, апиксабан 5 мг дважды в день.",
        contact="Пациент: женщина 64 лет, апиксабан 5 мг, тел. +998 90 123 45 67, anna@example.com",
        name="Иванова", clinical="апиксабан 5 мг",
    ),
    "uz": dict(
        named="Bemor: Karimova Dilnoza, 64 yoshli ayol, apiksaban 5 mg kuniga 2 marta.",
        clean="Bemor: 64 yoshli ayol, apiksaban 5 mg kuniga 2 marta.",
        unlabelled="64 yoshli ayol Karimova Dilnoza, apiksaban 5 mg kuniga 2 marta.",
        altered="B-r: Karimova Dilnoza, 64 yoshli ayol, apiksaban 5 mg kuniga 2 marta.",
        contact="Bemor: 64 yoshli ayol, apiksaban 5 mg, tel. +998 90 123 45 67, dilnoza@example.com",
        name="Karimova", clinical="apiksaban 5 mg",
    ),
    "uz-cyrl": dict(
        named="Бемор: Каримова Дилноза, 64 ёшли аёл, апиксабан 5 мг кунига 2 марта.",
        clean="Бемор: 64 ёшли аёл, апиксабан 5 мг кунига 2 марта.",
        unlabelled="64 ёшли аёл Каримова Дилноза, апиксабан 5 мг кунига 2 марта.",
        altered="Б-р: Каримова Дилноза, 64 ёшли аёл, апиксабан 5 мг кунига 2 марта.",
        contact="Бемор: 64 ёшли аёл, апиксабан 5 мг, тел. +998 90 123 45 67, dilnoza@example.com",
        name="Каримова", clinical="апиксабан 5 мг",
    ),
}
LANGUAGES = list(CASES)


@pytest.fixture(autouse=True)
def bounded_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def sources(case_line: str, document_line: str | None = None) -> dict[str, str]:
    texts = {"case_history": BASE + "\n" + case_line}
    if document_line is not None:
        texts["document:12"] = "Discharge summary\n" + document_line
    return texts


def run(texts: dict[str, str], language: str, withhold=(), release=()):
    # The worker's concatenation (jobs/worker._candidate_case_text) of one document source.
    case_text = texts["case_history"] + "".join(
        f"\n\n[source_id={sid}] RECORDED SOURCE (snapshot_captured_at=x; temporal_status=current):\n{text}"
        for sid, text in texts.items()
        if sid != "case_history"
    )
    provider = RecordingProvider(hooks=dict(candidate_hooks.HOOKS))
    provider.requests = []
    pipeline = CandidatePipeline(
        llm=provider, evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench",
    )
    outcome = asyncio.run(pipeline.run(
        case_text=case_text, target_language=language, source_ids=list(texts), source_texts=texts,
        accepted_withheld_label_lines=tuple(withhold), released_label_lines=tuple(release),
    ))
    return outcome, provider.requests


def bodies(requests) -> list[str]:
    return [json.dumps([r.system, r.user_message], ensure_ascii=False) for r in requests]


def assert_three_calls(outcome, requests) -> None:
    assert outcome.disposition == "PROCEED", (outcome.failure, outcome.findings)
    assert [r.generation_stage for r in requests] == STAGES


def assert_nothing_sent(outcome, requests) -> None:
    assert requests == [] and outcome.physical_calls == 0
    assert outcome.failure == "source_preparation_unresolved"


# -- confirmed, withheld, absent ---------------------------------------------------


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_confirmed_line_reaches_all_three_calls_as_written(language):
    line = CASES[language]["clean"]
    texts = sources(line)
    outcome, requests = run(texts, language, release=ambiguous_label_keys(texts))
    assert_three_calls(outcome, requests)
    for body in bodies(requests):
        assert line in body
    assert outcome.attested_label_lines == 1
    assert outcome.source_preparation_redactions == []


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_withheld_line_is_absent_from_every_call_and_disclosed(language):
    case = CASES[language]
    texts = sources(case["named"])
    outcome, requests = run(texts, language, withhold=ambiguous_label_keys(texts))
    assert_three_calls(outcome, requests)
    for body in bodies(requests):
        assert case["name"] not in body
        assert "source_preparation_redactions" in body  # the model is told text was withheld
    assert [r["reason"] for r in outcome.source_preparation_redactions] == ["ambiguous_patient_descriptor"]
    assert outcome.attested_label_lines == 0


@pytest.mark.parametrize("language", LANGUAGES)
def test_no_decision_sends_nothing(language):
    outcome, requests = run(sources(CASES[language]["clean"]), language)
    assert_nothing_sent(outcome, requests)


# -- duplicates across sources ------------------------------------------------------


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_same_line_in_two_sources_needs_a_decision_in_each(language):
    line = CASES[language]["clean"]
    texts = sources(line, line)
    case_key, document_key = sorted(ambiguous_label_keys(texts))
    assert case_key.startswith("case_history#") and document_key.startswith("document:12#")

    outcome, requests = run(texts, language, release=[case_key, document_key])
    assert_three_calls(outcome, requests)
    for body in bodies(requests):
        assert body.count(line) >= 2
    assert outcome.attested_label_lines == 2

    for decision in ({"release": [case_key]}, {"release": [case_key], "withhold": [document_key]}):
        with pytest.raises(PatientLabelAmbiguous):
            require_resolved(texts, decision.get("withhold", []), decision["release"])
        assert_nothing_sent(*run(texts, language, **decision))


# -- the decision is bound to the exact text -----------------------------------------


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_release_for_the_clean_line_does_not_release_a_line_with_a_name(language):
    case = CASES[language]
    confirmed = ambiguous_label_keys(sources(case["clean"]))
    outcome, requests = run(sources(case["named"]), language, release=confirmed)
    assert_nothing_sent(outcome, requests)


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("form", ["unlabelled", "altered"])
def test_a_line_whose_label_is_removed_or_unrecognised_is_treated_as_main_treats_it(language, form):
    """Not caught. The line is not detected, so no decision applies; what is sent is
    exactly what the de-identifier sends with no decision at all (main's behaviour)."""
    case = CASES[language]
    texts = sources(case[form])
    assert ambiguous_label_keys(texts) == []
    stale = ambiguous_label_keys(sources(case["clean"]))
    assert require_resolved(texts, [], stale) == ([], [])
    assert deidentify(texts["case_history"], keep_dates=True) == deidentify(
        texts["case_history"], keep_dates=True, release_label_line=lambda _line: True
    )
    undecided, undecided_requests = run(texts, language)
    released, released_requests = run(texts, language, release=stale)
    assert_three_calls(undecided, undecided_requests)
    assert bodies(released_requests) == bodies(undecided_requests)
    assert all(case["name"] in body for body in bodies(released_requests))
    assert released.attested_label_lines == 0


# -- what a release does not protect against -------------------------------------------


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_mistaken_release_sends_the_name_and_is_recorded(language):
    case = CASES[language]
    texts = sources(case["named"])
    outcome, requests = run(texts, language, release=ambiguous_label_keys(texts))
    assert_three_calls(outcome, requests)
    for body in bodies(requests):
        assert case["named"] in body
    assert outcome.attested_label_lines == 1


@pytest.mark.parametrize("language", LANGUAGES)
def test_phone_and_email_are_removed_from_a_released_line(language):
    case = CASES[language]
    texts = sources(case["contact"])
    outcome, requests = run(texts, language, release=ambiguous_label_keys(texts))
    assert_three_calls(outcome, requests)
    email = case["contact"].rsplit(" ", 1)[1]
    for body in bodies(requests):
        assert case["clinical"] in body
        assert "90 123 45 67" not in body and email not in body


# -- the key's secret -----------------------------------------------------------------


@pytest.fixture
def rotate_secret():
    original = settings.SECRET_KEY

    def rotate():
        object.__setattr__(settings, "SECRET_KEY", original + "-rotated")

    yield rotate
    object.__setattr__(settings, "SECRET_KEY", original)


@pytest.mark.parametrize("language", LANGUAGES)
def test_decisions_made_before_a_secret_key_rotation_are_refused(language, rotate_secret):
    texts = sources(CASES[language]["clean"])
    before = ambiguous_label_keys(texts)
    rotate_secret()
    after = ambiguous_label_keys(texts)
    assert after != before
    with pytest.raises(PatientLabelAmbiguous) as refused:
        require_resolved(texts, [], before)
    assert refused.value.keys == after
    assert_nothing_sent(*run(texts, language, release=before))
