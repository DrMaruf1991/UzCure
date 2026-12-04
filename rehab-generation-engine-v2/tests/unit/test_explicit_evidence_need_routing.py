"""Typed routing never turns a patient/asset gap into a literature search."""
import asyncio
from dataclasses import replace
import pytest

from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_three_stage_pipeline import _pipeline, CASE


@pytest.mark.parametrize('language', ['en', 'ru', 'uz', 'uz-cyrl'])
@pytest.mark.parametrize('state', ['PATIENT_FACT_MISSING', 'INTERNAL_ASSET_GAP', 'CONFLICTING_SUPPORT', 'SUPPORTED'])
def test_nonknowledge_need_is_disclosed_without_external_search(language, state, monkeypatch):
    monkeypatch.setattr(candidate_hooks, 'AUTHORED_STATEMENT_COUNT', 3)
    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        for query in value['evidence_queries']:
            query.update(status='REQUIRED', need_state=state)
        return value
    pipeline = _pipeline(SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, 'assess_patient_context': assess}))
    pipeline._execution = replace(pipeline._execution, minimum_evidence=True, explicit_need_states=True)
    outcome = asyncio.run(pipeline.run(case_text=CASE, target_language=language, source_ids=['src-1', 'src-2']))
    assert pipeline._evidence.retrievals == []
    assert len(candidate_hooks.call_one_routing(outcome.evidence_need_routing)) == 2
    assert all(row['declared_state'] == state and not row['external_search'] for row in candidate_hooks.call_one_routing(outcome.evidence_need_routing))
    assert 'author_grounded_rehabilitation_plan' in outcome.logical_stages
    assert outcome.disposition == 'PROCEED', outcome.findings
    assert len(outcome.calls) == 3
    assert outcome.artifact['evidence_need_routing'] == outcome.evidence_need_routing


def test_knowledge_gap_keeps_required_search_and_call_one_cannot_declare_a_technical_failure(monkeypatch):
    monkeypatch.setattr(candidate_hooks, 'AUTHORED_STATEMENT_COUNT', 3)
    for state, expected in [('CLINICAL_EVIDENCE_GAP', 2), ('TECHNICAL_FAILURE', 0)]:
        def assess(req, value):
            value = candidate_hooks.assess(req, value)
            for query in value['evidence_queries']:
                query.update(status='REQUIRED', need_state=state)
            return value
        pipeline = _pipeline(SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, 'assess_patient_context': assess}))
        pipeline._execution = replace(pipeline._execution, minimum_evidence=True, explicit_need_states=True)
        outcome = asyncio.run(pipeline.run(case_text=CASE, target_language='en', source_ids=['src-1', 'src-2']))
        assert len(pipeline._evidence.retrievals) == expected
        if state == 'TECHNICAL_FAILURE':
            # C1-2: not a state the assessor can observe; its schema refuses it
            # as a contract violation of the model answer (retryable), never a
            # non-retryable "local runtime failure" of this server.
            assert 'author_grounded_rehabilitation_plan' not in outcome.logical_stages
            assert outcome.disposition == 'TECHNICAL_FAILURE'
            assert outcome.failure == 'missing_required_fields'


@pytest.mark.parametrize('mode,contract,valid', [
    ('all_planned', 'typed-v1', False), ('required_only', 'typed-v1', True),
    ('required_only', 'unknown', False), ('all_planned', 'legacy', True),
])
def test_typed_need_policy_requires_explicit_compatible_contract(mode, contract, valid):
    from copy import deepcopy
    from app.features.plan_generation.policy.bundle import bundle_from_payload, PolicyBundleError
    from app.features.plan_generation.policy.execution_contract import ExecutionContract
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    payload = deepcopy(BENCH_POLICY_PAYLOAD)
    payload.setdefault('evidence_source_requirements', {}).update(
        external_search_mode=mode, evidence_need_contract=contract)
    if not valid:
        with pytest.raises(PolicyBundleError):
            ExecutionContract.from_bundle(bundle_from_payload(payload))
    else:
        assert ExecutionContract.from_bundle(bundle_from_payload(payload)).explicit_need_states == (contract == 'typed-v1')


def test_typed_schema_preserves_source_authority_and_legacy_schema():
    from app.features.plan_generation.application.assessment_source_contract import assessment_schema
    from app.features.plan_generation.application.evidence_need_routing import ASSESSABLE_NEED_STATES
    legacy = assessment_schema(['source-a'])
    typed = assessment_schema(['source-a'], explicit_need_states=True)
    item = typed['properties']['evidence_queries']['items']
    assert item['properties']['need_state']['enum'] == list(ASSESSABLE_NEED_STATES)
    assert 'TECHNICAL_FAILURE' not in ASSESSABLE_NEED_STATES
    assert 'need_state' in item['required']
    assert item['properties']['origin_ids']['minItems'] == 1
    assert item['properties']['origin_ids']['items']['enum'] == ['source-a']
    assert 'need_state' not in legacy['properties']['evidence_queries']['items']['properties']

