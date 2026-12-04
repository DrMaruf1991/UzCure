"""Opt-in replay of a recorded staging canary; no provider or database access."""
import asyncio
import copy
import json
import os
from pathlib import Path

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.ports import EvidenceArticle, LLMResponse, RegistryExercise, RegistryPool, RegistryVocabulary
from app.features.plan_generation.policy.bundle import bundle_from_payload


def replay_recording(filename):
    recorded = json.loads(Path(filename).read_text(encoding='utf-8-sig'))
    records = recorded['records']
    assessed_input = json.loads(records['assess_patient_context']['request']['user_message'])
    authored_input = json.loads(records['author_grounded_rehabilitation_plan']['request']['user_message'])
    calls = []
    class Provider:
        async def call_with_tool(self, request):
            calls.append(request.generation_stage)
            assert request.generation_stage in records, 'Replay must not buy a repair or new stage'
            return LLMResponse(tool_input=copy.deepcopy(records[request.generation_stage]['response']),
                raw_text='', input_tokens=0, output_tokens=0, cache_read_tokens=0,
                cache_creation_tokens=0, latency_ms=0, model='recorded-no-api', estimated_cost_usd=0)
    class Registry:
        async def vocabulary(self):
            return RegistryVocabulary(**{k:tuple(v) for k,v in recorded['vocabulary'].items()})
        async def pool_for(self, **kwargs):
            return RegistryPool([RegistryExercise(**r) for r in recorded['registry']['exercises']],
                functional_targeting=recorded['registry'].get('functional_targeting'))
    class Evidence:
        async def retrieve(self, query):
            assert recorded.get('evidence'), 'A patient-fact gap must not cause a literature search'
            return [EvidenceArticle(**row) for row in recorded['evidence']['articles']
                    if query.query_id in row.get('query_ids', [])]
    policy = json.loads((Path(__file__).resolve().parents[2] /
        'policy_bundles/uzcure-rehab-policy-2026-10-03.staging.json').read_text(encoding='utf-8'))
    pipe = CandidatePipeline(llm=Provider(), exercise_repo=Registry(), evidence_retriever=Evidence(),
        policy=bundle_from_payload(policy), provider_name='openai')
    out = asyncio.run(pipe.run(case_text=assessed_input['case'], target_language=assessed_input['target_language'],
        source_ids=assessed_input['source_ids'], source_texts=authored_input['original_sources']))
    return out, calls


def test_recorded_patient_fact_gap_preserves_doctor_review_without_literature_search():
    filename = os.getenv('MINIMUM_RECORDED_FIXTURE')
    if not filename:
        pytest.skip('Protected staging replay fixture not supplied')
    out, calls = replay_recording(filename)
    assert out.disposition == 'PROCEED', out.findings
    assert len(calls) == 3
    assert out.artifact['timeline']['state'] == 'AWAITING_DOCTOR'
    graph = out.artifact['recommendation_coverage']
    duration = next(r for r in graph['recommendations'] if r['claim_path']=='plan_metadata.total_duration_weeks')
    assert duration['state'] == 'PATIENT_FACT_MISSING'
    assert duration['verdict'] == 'UNSUPPORTED'
    need = next(r for r in graph['intake_requirements'] if r['query_id']=='tha_rehabilitation_five_weeks_postoperative')
    assert need['state'] == 'PATIENT_FACT_MISSING'
    assert not need['independently_supported']


def test_recorded_faithful_disclosure_does_not_claim_the_patient_fact_is_known():
    filename = os.getenv('MINIMUM_DISCLOSURE_RECORDED_FIXTURE')
    if not filename:
        pytest.skip('Protected disclosure replay fixture not supplied')
    from app.features.plan_generation.application.recommendation_coverage import validate_states
    recorded = json.loads(Path(filename).read_text(encoding='utf-8-sig'))
    verification = recorded['records']['verify_complete_artifact']
    claims = json.loads(verification['request']['user_message'])['claims']
    assert validate_states(verification['response']['verdicts'], claims=claims) is None
    from jsonschema import Draft202012Validator
    from app.features.plan_generation.application.verifier_source_contract import verifier_source_contract
    previous_item = verification['request']['tool_schema']['properties']['verdicts']['items']
    ordinary = previous_item['anyOf'][0]['properties']['source_ids']['items']['enum']
    contract = verifier_source_contract(claims, ordinary,
        coverage_need_ids=['tha_rehabilitation_five_weeks_postoperative'])
    assert contract.constrained
    validator = Draft202012Validator(contract.schema['properties']['verdicts']['items'])
    # On the wire a localization row cites nothing; the server binds its own source.
    from app.features.plan_generation.application.verifier_source_contract import bind_localization_sources
    recorded_rows = verification['response']['verdicts']
    wire = [dict(r, source_ids=[]) if r['claim_path'] in contract.bound_sources else r for r in recorded_rows]
    assert {r['claim_path'] for r in wire if not validator.is_valid(r)} == {
        'plan_metadata.post_discharge_cap_weeks', 'uncertainty.3'}
    assert bind_localization_sources(
        [r for r in wire if r['claim_path'] in contract.bound_sources], contract
    ) == [r for r in recorded_rows if r['claim_path'] in contract.bound_sources]
    out, calls = replay_recording(filename)
    # This recording ALSO contains two ordinary SUPPORTED claims without any
    # source IDs. Do not fabricate those citations to turn a replay green.
    assert out.disposition == 'TECHNICAL_FAILURE'
    assert calls[:3] == list(recorded['records'])
    # No repair response was recorded. The fixture refuses that operation,
    # instead of inventing an answer or dispatching an external request.
    assert all(stage in recorded['records'] or stage == 'repair_rejected_artifact_paths' for stage in calls)
    assert not any('contradicts the verification verdict' in f.get('detail', '') for f in out.findings)
    # The public stop funnel now delivers a signed, non-actionable doctor draft,
    # never the rejected authored plan. Preserve the original no-content intent
    # through the shared safety oracle instead of requiring a retired envelope.
    from tests.never_fail_support import assert_delivered_as_draft
    from app.features.plan_generation.application.doctor_draft import MODEL_OUTPUT_UNUSABLE
    from app.features.plan_generation.application.pipeline.plan_body import artifact_signature
    assert_delivered_as_draft(out, cause=MODEL_OUTPUT_UNUSABLE)
    assert out.artifact['approval_state'] == 'AWAITING_DOCTOR_REVIEW'
    # The oracle must reject authored content even when its signature is valid.
    tainted = copy.deepcopy(out)
    tainted.artifact['plan']['phases'] = [{'phase_number': 1, 'exercises': [{'name': 'synthetic adversarial content'}]}]
    tainted.artifact['artifact_signature'] = artifact_signature(tainted.artifact)
    with pytest.raises(AssertionError):
        assert_delivered_as_draft(tainted, cause=MODEL_OUTPUT_UNUSABLE)


def test_recorded_russian_timeline_gap_remains_unverified_but_reaches_doctor_review():
    filename = os.getenv('MINIMUM_TIMELINE_RECORDED_FIXTURE')
    if not filename:
        pytest.skip('Protected Russian recovery recording not supplied')
    out, calls = replay_recording(filename)
    assert out.disposition == 'PROCEED', out.findings
    assert len(calls) == 3
    assert out.artifact['timeline']['state'] == 'AWAITING_DOCTOR'
    graph = out.artifact['recommendation_coverage']
    duration = next(r for r in graph['recommendations'] if r['claim_path'] == 'plan_metadata.total_duration_weeks')
    assert duration['state'] == 'CLINICAL_EVIDENCE_GAP'
    assert duration['verdict'] == 'UNSUPPORTED'
    assert duration['review_dependency']['gate'] == 'timeline_confirmation'
    need = next(r for r in graph['intake_requirements'] if r['query_id'] == 'stroke_rehabilitation_functional_recovery')
    assert need['state'] == 'CLINICAL_EVIDENCE_GAP'
    assert not need['independently_supported']
    # Coverage/2 delegates this unresolved requirement to the existing timeline
    # editor. The single authoritative Approve action is the doctor's confirmation.
    assert graph['contract'] == 'recommendation-coverage/2'
    assert not need['doctor_decision_required']
    assert need['doctor_decision_requirement_ids'] == []
    assert duration['requirement_id'] in need['review_deferred_requirement_ids']
    assert out.artifact['approval_state'] == 'AWAITING_DOCTOR_REVIEW'
    from app.features.plan_generation.application.approval_use_case import timeline_awaiting_doctor
    assert 'plan_metadata.total_duration_weeks' in timeline_awaiting_doctor({'__meta': {'artifact': out.artifact}})
