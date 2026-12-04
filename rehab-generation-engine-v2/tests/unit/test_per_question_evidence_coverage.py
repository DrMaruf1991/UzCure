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
def test_partial_required_pack_is_authored_with_the_gap_disclosed(language):
    """EV-4 (staging aa715cc2, df81cf0a): one required question without a
    source no longer discards the case after Call 1."""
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
    assert len([q for q in pipeline._evidence.retrievals if not str(q.query_id).startswith('gap:')]) == 2  # Call 1's questions
    assert 'author_grounded_rehabilitation_plan' in outcome.logical_stages
    assert outcome.disposition == 'PROCEED', outcome.findings
    gap = next(f for f in outcome.findings if f['kind'] == 'required_evidence_coverage_gap')
    # A stale cached label never credits the unanswered question.
    # q-drug (Call 1, cache stale) and the exercise need's conditional question, whose
    # search the Partial double also leaves empty (candidate 34).
    assert gap['outcome'] == 'DOCTOR_ATTENTION' and gap['paths'] == ['q-drug', 'gap:need-exercise']
    assert outcome.artifact['requires_verification_findings_review'] is True

@pytest.mark.parametrize('language', ['en', 'ru', 'uz', 'uz-cyrl'])
@pytest.mark.parametrize('cap,required,expect_gap', [(8, True, None), (1, True, 'required_evidence_not_searched'), (1, False, None)])
def test_complete_coverage_and_capped_questions(language, cap, required, expect_gap):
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
    assert 'author_grounded_rehabilitation_plan' in outcome.logical_stages
    gaps = [f for f in outcome.findings
            if f['kind'] in ('required_evidence_coverage_gap', 'required_evidence_not_searched')]
    assert [f['kind'] for f in gaps] == ([expect_gap] if expect_gap else [])
    if gaps:
        # C1-1: the capped question was never searched and is named as such.
        assert gaps[0]['paths'] == ['q-drug'] and gaps[0]['outcome'] == 'DOCTOR_ATTENTION'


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
    # NEVER-FAIL d8 (B2B): the question that reuses another's id is not searched
    # (it could credit the wrong question); the first is, and the run goes on.
    assert 'author_grounded_rehabilitation_plan' in outcome.logical_stages
    assert [q.query_id for q in evidence.retrievals] == ['shared-id']
    (finding,) = [f for f in outcome.findings if f.get('kind') == 'evidence_routing_invalid']
    assert 'identifier' in finding['detail'] and finding['paths'] == ['shared-id']


def test_a_disclosed_gap_is_a_record_the_doctor_may_decide_on():
    """EV-4, REWRITTEN 2026-10-11 (root G-A, owner rule: minimum safety layer).
    The gap is disclosed to the doctor as a server finding (gate `record`) and
    a decision on it is accepted and recorded; it no longer refuses approval
    by itself. Made a required decision through the plan-level flag, every
    evidence gap turned every finding of the plan into a blocker (staging hip
    092c21f0: 21 blocking tasks, 32 of 36 required findings graded PROCEED /
    DOCTOR_ATTENTION / ungraded)."""
    from app.features.plan_generation.application.candidate_runner import to_generation_outcome
    from app.features.plan_generation.domain.findings import reconcile_dispositions

    class Empty(BenchEvidence):
        async def retrieve(self, query):
            self.retrievals.append(query)
            return []

    pipeline = _pipeline(SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS)))
    pipeline._evidence = Empty()
    outcome = asyncio.run(pipeline.run(case_text=CASE, target_language='ru', source_ids=['src-1', 'src-2']))
    generated = to_generation_outcome(outcome, 'ru')
    result = {'__meta': {'artifact': outcome.artifact},
              'findings': [row.model_dump() for row in generated.plan.findings]}
    gap_rows = [r for r in result['findings'] if r['code'] == 'REQUIRED_EVIDENCE_COVERAGE_GAP']
    assert gap_rows
    assert {r['gate'] for r in gap_rows} == {'record'}
    reconcile_dispositions(result, [])  # disclosed, not a blocker
    decided = reconcile_dispositions(
        result, [{'finding_id': r['finding_id'], 'disposition': 'acknowledged'} for r in result['findings']])
    assert {r['finding_id'] for r in gap_rows} <= {d['finding_id'] for d in decided}
