"""Server review copy must state the condition the reader actually receives."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_runner import c4_findings
from app.features.plan_generation.application.review_localization import review_detail
from tests.unit.test_a_held_sentence_delivers_its_language import _derive, GOAL


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-cyrl"])
def test_unsearched_experiment_evidence_has_reader_language_copy(language):
    pipeline = object.__new__(CandidatePipeline)
    run = SimpleNamespace(strategy="single_llm", assessment={"evidence_queries": [
        {"query_id": "q1", "intervention": "supplied intervention", "condition": "supplied context"},
    ]}, outcome=SimpleNamespace(findings=[]))
    asyncio.run(pipeline._skip_external_evidence_single_request(run))
    finding = run.outcome.findings[0]
    row = c4_findings([finding], language)[0]
    expected = review_detail("EVIDENCE_NOT_RETRIEVED_SINGLE_REQUEST", language)
    assert expected, "The experimental evidence limitation needs reviewed copy in every supported language"
    assert row.detail == expected and row.detail != finding["detail"]
    assert row.code == "EVIDENCE_NOT_RETRIEVED_SINGLE_REQUEST"
    if language != "en":
        assert row.detail != review_detail(row.code, "en")


@pytest.mark.parametrize("language,unavailable_claim", [
    ("en", "not yet available in that language"),
    ("ru", "план на этом языке пока недоступен"),
    ("uz", "reja hozircha shu tilda mavjud emas"),
    ("uz-cyrl", "режа ҳозирча шу тилда мавжуд эмас"),
])
def test_a_readable_language_with_held_text_is_never_described_as_unavailable(language, unavailable_claim):
    master, views = _derive(reject=lambda english, lang: lang == "uz" and english == GOAL)
    assert views["presentations"]["uz"]["state"] == "READY"
    assert views["presentations"]["uz"]["held_paths"]
    row = c4_findings([{"kind": "presentation_text_not_equivalent", "outcome": "PROCEED",
                        "paths": ["phases.0.goal"], "language": "uz"}], language)[0]
    assert row.detail and unavailable_claim not in row.detail
    assert row.code == "PRESENTATION_TEXT_NOT_EQUIVALENT"
