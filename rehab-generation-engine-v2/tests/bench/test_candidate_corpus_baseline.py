"""P1-T14: the three-call pipeline over the committed four-language corpus has a
committed call-count and prompt-size baseline, and drift fails."""

from __future__ import annotations

import asyncio
import json

from tests.bench.candidate_corpus import BASELINE, corpus_cases, drift, measure

THREE_CALLS = {
    "assess_patient_context": 1,
    "author_grounded_rehabilitation_plan": 1,
    "verify_complete_artifact": 1,
}


def test_the_corpus_is_sixteen_real_cases_in_four_languages():
    cases = corpus_cases()
    assert len(cases) == 16
    assert {language for _, language, _ in cases} == {"en", "ru", "uz", "uz-cyrl"}


def test_every_corpus_case_is_three_layers_and_one_verification_call():
    for row in asyncio.run(measure()):
        assert row["disposition"] == "PROCEED", row
        assert row["calls_by_stage"] == THREE_CALLS, row


def test_the_run_matches_the_committed_baseline():
    rows = asyncio.run(measure())
    assert drift(rows, json.loads(BASELINE.read_text(encoding="utf-8"))) == []


def test_drift_names_a_changed_call_count_and_prompt_growth_but_not_a_shrink():
    base = [
        {
            "case_id": "c",
            "disposition": "PROCEED",
            "physical_calls": 3,
            "calls_by_stage": THREE_CALLS,
            "evidence_retrievals": 4,
            "input_chars": 1000,
        }
    ]
    grown = [{**base[0], "physical_calls": 4, "input_chars": 1100}]
    searched = [{**base[0], "evidence_retrievals": 5}]
    shrunk = [{**base[0], "input_chars": 900}]
    assert drift(grown, base) == ["c: physical_calls 3 -> 4", "c: input_chars 1000 -> 1100"]
    assert drift(searched, base) == ["c: evidence_retrievals 4 -> 5"]
    assert drift(shrunk, base) == []
