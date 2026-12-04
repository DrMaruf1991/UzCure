"""Staging policy regression with deterministic providers; no clinical certification."""
import asyncio
import json
from pathlib import Path

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider

POLICY = json.loads((Path(__file__).resolve().parents[2] / 'policy_bundles/uzcure-rehab-policy-2026-10-02.candidate.json').read_text(encoding='utf-8'))
CASE = 'Adult undergoing rehabilitation after surgery. The supplied record describes functional limitations and current treatments. The clinician requests an individualized rehabilitation draft for review.'


@pytest.mark.parametrize('language', ['en', 'ru', 'uz', 'uz-cyrl'])
def test_only_required_evidence_is_dispatched_in_each_language(monkeypatch, language):
    monkeypatch.setattr(candidate_hooks, 'AUTHORED_STATEMENT_COUNT', 12)
    evidence = BenchEvidence()
    provider = SchemaDrivenProvider(hooks=candidate_hooks.HOOKS)
    pipeline = CandidatePipeline(llm=provider, evidence_retriever=evidence,
        exercise_repo=BenchExerciseRepo(), policy=bundle_from_payload(POLICY), provider_name='openai')
    outcome = asyncio.run(pipeline.run(case_text=CASE, target_language=language, source_ids=['case_history']))
    assert [q.status for q in evidence.retrievals] == ['REQUIRED']
    assert outcome.disposition == 'PROCEED', outcome.failure
    assert len(outcome.logical_stages) == 3
    assert outcome.physical_calls == 3


def test_unanswered_required_evidence_is_not_downgraded_to_supported(monkeypatch):
    monkeypatch.setattr(candidate_hooks, 'AUTHORED_STATEMENT_COUNT', 12)
    pipeline = CandidatePipeline(llm=SchemaDrivenProvider(hooks=candidate_hooks.HOOKS),
        evidence_retriever=BenchEvidence(per_query=0), exercise_repo=BenchExerciseRepo(),
        policy=bundle_from_payload(POLICY), provider_name='openai')
    outcome = asyncio.run(pipeline.run(case_text=CASE, target_language='en', source_ids=['case_history']))
    assert outcome.disposition != 'PROCEED'
    assert len(outcome.logical_stages) == 1
    assert outcome.artifact is None


@pytest.mark.parametrize('language', ['en', 'ru', 'uz', 'uz-cyrl'])
def test_no_evidence_gap_does_not_buy_a_literature_search(monkeypatch, language):
    monkeypatch.setattr(candidate_hooks, 'AUTHORED_STATEMENT_COUNT', 12)
    def assess(request, value):
        value = candidate_hooks.assess(request, value)
        value['evidence_queries'] = []
        return value
    evidence = BenchEvidence()
    pipeline = CandidatePipeline(llm=SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, 'assess_patient_context': assess}),
        evidence_retriever=evidence, exercise_repo=BenchExerciseRepo(),
        policy=bundle_from_payload(POLICY), provider_name='openai')
    outcome = asyncio.run(pipeline.run(case_text=CASE, target_language=language, source_ids=['case_history']))
    assert evidence.retrievals == []
    assert len(outcome.logical_stages) == 3
    assert outcome.disposition == 'PROCEED', outcome.failure
