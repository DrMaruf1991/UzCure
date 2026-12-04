"""A hit for one question cannot satisfy another required question."""
import asyncio
from dataclasses import replace
import pytest
from tests.bench import candidate_hooks
from tests.bench.fixtures import BenchEvidence
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_repair_gate_does_not_hold_on_bookkeeping import _pipeline, CASE
from app.features.plan_generation.policy.execution_contract import ExecutionContract

@pytest.mark.parametrize('language', ['en', 'ru', 'uz', 'uz-cyrl'])
def test_partial_required_pack_stops_before_author(language):
    hooks = dict(candidate_hooks.HOOKS)
    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        for q in value['evidence_queries']:
            q['status'] = 'REQUIRED'
        return value
    hooks['assess_patient_context'] = assess
    provider = SchemaDrivenProvider(hooks=hooks)
    pipeline = _pipeline(provider)
    pipeline._execution = ExecutionContract(minimum_evidence=True)
    class Partial(BenchEvidence):
        async def retrieve(self, query):
            if query.query_id != 'q-exercise':
                self.retrievals.append(query)
                return []
            # A stale cached query label must not credit the unanswered query.
            return [replace(x, query_ids=('q-drug',)) for x in await super().retrieve(query)]
    pipeline._evidence = Partial()
    outcome = asyncio.run(pipeline.run(case_text=CASE, target_language=language, source_ids=['src-1','src-2']))
    assert len(pipeline._evidence.retrievals) == 2
    assert 'author_grounded_rehabilitation_plan' not in outcome.logical_stages
    assert outcome.technical_failure is not None

@pytest.mark.parametrize('language', ['en', 'ru', 'uz', 'uz-cyrl'])
@pytest.mark.parametrize('cap,required,expect_author', [(8, True, True), (1, True, False), (1, False, True)])
def test_complete_coverage_and_capped_questions(language, cap, required, expect_author):
    hooks = dict(candidate_hooks.HOOKS)
    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        if required:
            for q in value['evidence_queries']:
                q['status'] = 'REQUIRED'
        return value
    hooks['assess_patient_context'] = assess
    pipeline = _pipeline(SchemaDrivenProvider(hooks=hooks))
    pipeline._execution = ExecutionContract(minimum_evidence=True)
    pipeline._max_evidence_queries = cap
    outcome = asyncio.run(pipeline.run(case_text=CASE, target_language=language, source_ids=['src-1','src-2']))
    assert ('author_grounded_rehabilitation_plan' in outcome.logical_stages) is expect_author
    gaps = [f for f in outcome.findings if f['kind'] == 'required_evidence_coverage_gap']
    assert bool(gaps) is (not expect_author)
    if gaps:
        assert gaps[0]['paths'] == ['q-drug']


def test_dispatch_stamps_current_ids_and_deduplicates_without_trusting_cached_labels():
    from tests.unit.test_the_planned_evidence_questions_are_deduplicated import _q
    class Stale(BenchEvidence):
        async def retrieve(self, query):
            return [replace(a, query_ids=('unasked', 'old-patient-query')) for a in await super().retrieve(query)]
    pipeline = _pipeline(SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS)))
    evidence = Stale()
    pipeline._evidence = evidence
    pack = asyncio.run(pipeline._retrieve([_q('current-1', 'gait'), _q('current-2', 'gait')]))
    assert len(evidence.retrievals) == 1
    assert pack
    assert all(set(a.query_ids) == {'current-1', 'current-2'} for a in pack)


def test_conflicting_question_id_cannot_credit_a_different_question():
    hooks = dict(candidate_hooks.HOOKS)
    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        for q in value['evidence_queries']:
            q['status'] = 'REQUIRED'
            q['query_id'] = 'shared-id'
        return value
    hooks['assess_patient_context'] = assess
    pipeline = _pipeline(SchemaDrivenProvider(hooks=hooks))
    pipeline._execution = ExecutionContract(minimum_evidence=True)
    evidence = BenchEvidence()
    pipeline._evidence = evidence
    outcome = asyncio.run(pipeline.run(case_text=CASE, target_language='en', source_ids=['src-1','src-2']))
    assert 'author_grounded_rehabilitation_plan' not in outcome.logical_stages
    assert evidence.retrievals == []
    assert any('question identifiers' in str(f.get('detail', '')) for f in outcome.findings)
