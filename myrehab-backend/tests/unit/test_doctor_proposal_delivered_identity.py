"""Refusal identity stays authored; actionable proposal addresses stay delivered."""
from copy import deepcopy

import pytest

from tests.bench import candidate_hooks
from tests.unit.test_october_policy_execution import run


def test_c4_displays_delivered_location_without_reidentifying_refusal_or_proposal():
    from app.features.plan_generation.application.candidate_runner import c4_findings

    old, new = 'phases.1.exercises.1', 'phases.1.exercises.0'
    findings = [
        {'kind': 'clinical_proposal_awaiting_doctor', 'paths': [old],
         'subjects': {old: {'text': 'Retained proposal', 'source': 'plan'}},
         'delivered_paths': {old: new}},
        {'kind': 'unverified_claims_withheld', 'paths': [new],
         'subjects': {new: {'text': 'Removed contradictory exercise', 'source': 'plan'}}},
    ]
    before = c4_findings([{k: v for k, v in row.items() if k != 'delivered_paths'}
                          for row in findings])
    after = c4_findings(findings)
    assert [row.finding_id for row in after] == [row.finding_id for row in before]
    assert len(after) == 2
    assert after[0].claim_path == new
    assert after[0].subject == 'Retained proposal'
    assert after[1].claim_path == new
    assert after[1].subject == 'Removed contradictory exercise'


@pytest.mark.parametrize('phase_index', [0, 1])
def test_retained_second_exercise_has_its_delivered_address(monkeypatch, phase_index):
    monkeypatch.setattr(candidate_hooks, 'AUTHORED_STATEMENT_COUNT', 12)
    old = f'phases.{phase_index}.exercises.1'
    new = f'phases.{phase_index}.exercises.0'
    def author(req,value):
        value=candidate_hooks.author(req,value)
        if phase_index:
            phase = deepcopy(value['plan']['phases'][0])
            value['plan']['phases'].append(phase)
        first=value['plan']['phases'][phase_index]['exercises'][0]
        retained=deepcopy(first)
        retained['notes']='Distinct retained proposal subject.'
        value['plan']['phases'][phase_index]['exercises']=[first,retained]
        return value
    def verify(req,value):
        value=candidate_hooks.verify(req,value)
        for row in value['verdicts']:
            if row['claim_path']==new:
                row.update(verdict='CONTRADICTED',repairable=False,
                           reason_codes=['CONTRADICTED'],repair_instruction='Remove the contradicted exercise.')
            if row['claim_path']==old:
                row.update(verdict='NOT_APPLICABLE',repairable=False,
                           reason_codes=['POPULATION_UNESTABLISHED'],repair_instruction='Doctor review required.')
        return value
    outcome,_,_=run(hooks={'author_grounded_rehabilitation_plan':author,'verify_complete_artifact':verify})
    assert outcome.disposition=='PROCEED', outcome.findings
    exercises=outcome.artifact['plan']['phases'][phase_index]['exercises']
    assert len(exercises)==1 and exercises[0]['notes']=='Distinct retained proposal subject.'
    proposals=outcome.artifact['doctor_review_proposals']
    assert set(proposals)=={new}
    assert proposals[new]['original_path']==old
    assert proposals[new]['verified'] is False
    finding=next(f for f in outcome.findings if f.get('kind')=='clinical_proposal_awaiting_doctor')
    assert finding['paths']==[old]
    assert finding['delivered_paths']=={old:new}
    assert new in outcome.withheld_paths  # original hard-refusal identity was not rewritten
    assert proposals[new]['verdict'] == 'NOT_APPLICABLE'
    assert not any(row.get('claim_path') == new
                   for row in outcome.artifact['plan']['claim_provenance'])
    if phase_index:
        assert outcome.artifact['plan']['phases'][0]['exercises']
        assert not any(path.startswith('phases.0.') for path in proposals)
