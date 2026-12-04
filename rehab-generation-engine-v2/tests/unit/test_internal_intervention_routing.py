"""Already-assessed clinical interventions must reach internal SQL before evidence."""
import asyncio
import pytest
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.unit.test_minimum_staging_policy import policy_payload

@pytest.mark.parametrize('language', ['en','ru','uz','uz-cyrl'])
def test_required_interventions_reach_existing_registry_search_without_another_model(language):
    requests=[]
    class Registry:
        async def pool_for(self, **kwargs):
            requests.append(kwargs)
            return []
    class Forbidden:
        def __getattr__(self, name):
            raise AssertionError('Internal lookup must not call a model or external evidence')
    pipeline=CandidatePipeline(llm=Forbidden(),exercise_repo=Registry(),evidence_retriever=Forbidden(),
        policy=bundle_from_payload(policy_payload()),provider_name='openai')
    assessment={'target_language':language,
        'registry_targeting':{'specialties':['neuro'],'condition_keywords':['stroke_ischemic'],
                             'functional_targets':['ADL_DRESSING_001'],'body_regions':['GAIT','UL']},
        'evidence_queries':[
            {'status':'REQUIRED','need_state':'CLINICAL_EVIDENCE_GAP','intervention':'gait training'},
            {'status':'REQUIRED','need_state':'SUPPORTED','intervention':'upper limb task training'},
            {'status':'REQUIRED','need_state':'CLINICAL_EVIDENCE_GAP','intervention':'gait training'},
            {'status':'REQUIRED','need_state':'PATIENT_FACT_MISSING','intervention':'missing history'},
            {'status':'REQUIRED','need_state':'TECHNICAL_FAILURE','intervention':'retry'},
            {'status':'OPTIONAL','need_state':'CLINICAL_EVIDENCE_GAP','intervention':'optional question'},
        ]}
    asyncio.run(pipeline._registry_candidates(assessment))
    assert len(requests)==1
    # An assessed intervention is a TASK: it is resolved as a task phrase
    # against the registry's own names, not as a condition term.
    assert requests[0]['functional_targets']==['ADL_DRESSING_001','gait training','upper limb task training']
    assert requests[0]['condition_keywords']==['stroke_ischemic']


from tests.unit.test_registry_functional_coverage_boundaries import registry_db as registry_db
from tests.unit.test_registry_target_coverage import row
from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo


def test_sql_pool_preserves_exact_task_and_reaches_other_assessed_need_before_literature(registry_db):
    registry_db.add_all([row(f'A{i:02}', ['stroke_ischemic'], name=f'Other controlled task {i}', specialty='neuro')
                        for i in range(45)] + [
        row('DRESSING', ['stroke_ischemic'], name='Dressing Training', specialty='neuro'),
        row('Z_GAIT', ['stroke_ischemic'], name='Task-specific gait training', specialty='neuro')])
    registry_db.commit()
    assessment={'registry_targeting':{'specialties':['neuro'],'condition_keywords':['stroke_ischemic'],
                                     'functional_targets':['DRESSING']},
                'evidence_queries':[{'status':'REQUIRED','need_state':'CLINICAL_EVIDENCE_GAP',
                                     'query_id':'walking','intervention':'gait training'}]}
    policy=policy_payload()
    legacy=policy_payload();legacy['evidence_source_requirements'].pop('evidence_need_contract')
    def retrieve(payload):
        p=CandidatePipeline(llm=object(),exercise_repo=SqlExerciseRepo(registry_db),evidence_retriever=object(),
            policy=bundle_from_payload(payload),provider_name='openai')
        return asyncio.run(p._registry_candidates(assessment))
    before=retrieve(legacy);after=retrieve(policy)
    assert 'Z_GAIT' not in {r.exercise_id for r in before}
    assert {'DRESSING','Z_GAIT'} <= {r.exercise_id for r in after}
    assert len(after)==len(before)==40
    assert after.functional_targeting['clinical_fit_assessed'] is False
