"""Oct 1 staging: Call 1 omitted recorded pediatric weight; downstream lost it.

The source contains weight, but the accepted-fact projection does not. These
offline tests observe actual author/verifier request construction, not an LLM
claim that a field was used. Live certification is a separate release gate.
"""
import asyncio
import json
from copy import deepcopy

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.llm_functions import GROUNDED_REHAB_PLAN_SCHEMA
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider


class RecordingProvider(SchemaDrivenProvider):
    def __post_init__(self):
        self.requests = []

    async def call_with_tool(self, request):
        self.requests.append(request)
        return await super().call_with_tool(request)


def run_requests(*, text, hooks=None):
    provider = RecordingProvider(hooks=hooks or dict(candidate_hooks.HOOKS))
    provider.requests = []
    pipeline = CandidatePipeline(
        llm=provider, evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name='bench',
    )
    outcome = asyncio.run(pipeline.run(
        case_text=text, target_language='en', source_ids=['case_history'],
        source_texts={'case_history':text},
    ))
    return outcome, {r.tool_name:json.loads(r.user_message) for r in provider.requests}


BASE = '68-year-old woman after right knee arthroplasty. Pain 4/10 and walking with a frame. '
# Verbatim factual sentence omitted by Call 1 in cd25e0a6, 2026-10-01.
OMITTED = 'Бемор вазни 36 кг.'


def test_selective_assessment_cannot_hide_original_facts_from_author_or_verifier():
    source = BASE + OMITTED
    outcome, requests = run_requests(text=source)
    assert outcome.disposition == 'PROCEED', outcome.findings
    author = requests['author_grounded_rehabilitation_plan']
    assert OMITTED not in json.dumps(author['accepted_facts'], ensure_ascii=False)
    assert author.get('original_sources', {}).get('case_history') == source
    shared = requests['verify_complete_artifact']['shared_context']
    assert shared.get('original_sources', {}).get('case_history') == source


def test_plan_level_goals_are_authorable_and_doctor_notes_remain_owned():
    schema = GROUNDED_REHAB_PLAN_SCHEMA['properties']['plan']
    assert 'goals' in schema['properties']
    assert schema['properties']['goals']['items']['properties']['kind']['enum'] == ['primary','functional','outcome']
    assert 'doctor_notes' not in schema['properties']
    assert 'case_facts' not in schema['properties']


def test_original_sources_do_not_reintroduce_quarantined_identifiers():
    secret = 'QUARANTINED_PERSON_8742'
    hooks = dict(candidate_hooks.HOOKS)
    def assess(request, value):
        value = candidate_hooks.assess(request, value)
        value['field_classifications'].append({'field':'name','classification':'DIRECT_IDENTIFIER'})
        value['facts'].append({
            'field':'name','category':'identifier','value':secret,
            'source_id':'case_history','source_quote':secret,
            'presence':'present','temporality':'current','certainty':'confirmed',
            'reporter':'unknown','laterality':'unknown',
        })
        return value
    hooks['assess_patient_context'] = assess
    _, requests = run_requests(text=BASE + OMITTED + ' ' + secret, hooks=hooks)
    author=requests['author_grounded_rehabilitation_plan']
    context=author.get('original_sources',{})
    assert OMITTED in context.get('case_history','')
    assert secret not in json.dumps(author)
    assert secret not in json.dumps(requests['verify_complete_artifact'])


@pytest.mark.parametrize('identifier', [
    'Name: Test Person; ',
    'patient8742@example.test',
    'MRN: 874298162',
    '+998 90 123 45 67',
])
def test_deterministic_deidentification_precedes_all_calls_even_when_assessor_omits_identifier(identifier):
    _, requests = run_requests(text=BASE + OMITTED + '\n' + identifier)
    assert len(requests) == 3
    for request in requests.values():
        assert identifier not in json.dumps(request, ensure_ascii=False)
    assert OMITTED in json.dumps(requests['author_grounded_rehabilitation_plan'], ensure_ascii=False)
