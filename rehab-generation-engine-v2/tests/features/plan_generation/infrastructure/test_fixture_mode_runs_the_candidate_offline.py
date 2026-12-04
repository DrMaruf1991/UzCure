"""tests-deploy §4: LLM_FIXTURE_MODE runs the real three-call pipeline offline in
four languages, with no vendor and no PubMed."""

from __future__ import annotations

import asyncio
from dataclasses import asdict

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.application.ports import EvidenceQuery
from app.features.plan_generation.infrastructure import evidence_retriever as er
from app.features.plan_generation.infrastructure.fixture_provider import (
    FixtureEvidenceRetriever,
    FixtureLLMProvider,
)
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchExerciseRepo, bench_pool

CASES = {
    "en": "Adult after knee surgery. Walking with a frame and clinically stable.",
    "ru": "Взрослый после операции на колене. Ходит с ходунками, клинически стабилен.",
    "uz": "Tizza operatsiyasidan keyingi katta yoshli bemor. Yurish ramkasi bilan yuradi.",
    "uz-cyrl": "Тизза операциясидан кейинги катта ёшли бемор. Юриш рамкаси билан юради.",
}


@pytest.mark.parametrize("language", sorted(CASES))
def test_fixture_mode_runs_the_three_call_pipeline_offline(language):
    provider = FixtureLLMProvider()

    async def no_sleep(_):
        pass

    pipeline = CandidatePipeline(
        llm=CandidateRecoveryProvider(provider, sleep=no_sleep),
        evidence_retriever=FixtureEvidenceRetriever(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    outcome = asyncio.run(
        pipeline.run(
            case_text=CASES[language], target_language=language, source_ids=["case_history"]
        )
    )
    assert outcome.disposition == "PROCEED", outcome.findings[-3:]
    assert [row["stage"] for row in provider.calls] == [
        "assess_patient_context",
        "author_grounded_rehabilitation_plan",
        "verify_complete_artifact",
    ]
    assert {row["source"] for row in provider.calls} == {"synthesised"}
    assert outcome.artifact["plan"]["phases"][0]["exercises"][0]["origin"] == "registry"
    # A fixture job persists an evidence audit, as a funded one does.
    assert outcome.evidence_query_audit, "the fixture job's evidence audit is empty"


def test_fixture_mode_wires_the_local_evidence_stub(monkeypatch):
    from app.core import config

    monkeypatch.setattr(config.settings, "LLM_FIXTURE_MODE", True)
    assert isinstance(er.build_evidence_retriever(db=None), FixtureEvidenceRetriever)


def test_the_evidence_stub_is_deterministic_and_citable():
    query = EvidenceQuery(condition="rehabilitation", intervention="exercise", query_id="q1")
    retriever = FixtureEvidenceRetriever()
    with er.capture_call_audit() as captured:
        first = asyncio.run(retriever.retrieve(query))
    second = asyncio.run(FixtureEvidenceRetriever().retrieve(query))
    assert [a.pmid for a in first] == [a.pmid for a in second]
    assert all(len(a.pmid) == 8 and a.passage and a.url for a in first)
    # One row per query, in the shape PubMedEvidenceRetriever writes, and into the
    # checkpoint wrapper's basket too, which is what a worker job persists.
    assert (
        retriever.query_audit
        == captured
        == [
            {
                "query": asdict(query),
                "kind": "retrieval_summary",
                "outcome": "returned",
                "memo_hit": False,
                "duration_ms": 0.0,
                "pmids": [a.pmid for a in first],
                "estimated_cost_usd": None,
            }
        ]
    )


def test_fixture_mode_is_wrapped_by_the_same_recording_and_spend_leaf_as_a_funded_provider(
    monkeypatch,
):
    from app.core import config
    from app.features.plan_generation.infrastructure import llm_factory
    from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
    from app.features.plan_generation.infrastructure.rate_limit_retry_provider import (
        RateLimitRetryLLMProvider,
    )

    monkeypatch.setattr(config.settings, "LLM_FIXTURE_MODE", True)
    monkeypatch.setattr(llm_factory, "_cache", {})
    provider = llm_factory.build_llm_provider()
    # C10 reads llm_usage_logs, and P1-T2's cap lives in RecordingLLMProvider:
    # an unwrapped fixture would satisfy both with zero rows. `_accounted_leaf`
    # puts the per-leg 429 retry outermost (P1-T6), so the recorder is one in.
    assert isinstance(provider, RateLimitRetryLLMProvider)
    assert isinstance(provider._inner, RecordingLLMProvider)
