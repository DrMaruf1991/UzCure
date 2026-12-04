"""The reviewed API payload preserves clinically meaningful source attribution."""
from app.features.plan_generation.domain.entities import GeneratedPlan


def test_public_plan_keeps_claim_and_each_recommendation_evidence(sample_plan_payload):
    sample_plan_payload['medication_schedule']=[{'time':'08:00','medication':'Recorded medication','dose':'Recorded dose','instructions':'Recorded instructions','duration':'Recorded duration'}]
    sample_plan_payload['diet_plan']['supplements']=[{'name':'Recorded supplement','reason':'Recorded indication','frequency':'Recorded frequency','duration':'Recorded duration'}]
    plan=GeneratedPlan.model_validate(sample_plan_payload)
    plan.phases[0].exercises[0].evidence_pmids=['12345678']
    for item in plan.medication_schedule:
        item.evidence_pmids=['23456789']
    for item in plan.diet_plan.supplements:
        item.evidence_pmids=['34567890']
    api=plan.to_api_dict()
    assert api['claim_provenance']==plan.model_dump(mode='json')['claim_provenance']
    assert api['phases'][0]['exercises'][0]['evidence_pmids']==['12345678']
    assert 'exercise_id' not in api['phases'][0]['exercises'][0]
    assert all(item['evidence_pmids']==['23456789'] for item in api['medication_schedule'])
    assert all(item['evidence_pmids']==['34567890'] for item in api['diet_plan']['supplements'])
