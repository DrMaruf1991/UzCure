"""Only server-enumerated content verdicts may remove content from a draft."""
import copy
import json

import pytest

from app.features.plan_generation.application.candidate_pipeline import (
    consequential_plan_leaves,
    prune_plan,
)
from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run


@pytest.mark.parametrize('repairable', [False, True])
def test_rejected_parent_statement_does_not_delete_supported_children(monkeypatch, repairable):
    monkeypatch.setattr(candidate_hooks, 'AUTHORED_STATEMENT_COUNT', 12)
    original = {}

    def author(req, value):
        value = candidate_hooks.author(req, value)
        value['plan']['safety_alerts'] = [
            {'alert': 'First alert', 'detail': 'First detail.'},
            {'alert': 'Second alert', 'detail': 'Second detail.'},
            {'alert': 'Third alert', 'detail': 'Third detail.'},
        ]
        statement = copy.deepcopy(value['statements'][0])
        statement.update(claim_path='safety_alerts', text='The parent justification')
        value['statements'].append(statement)
        original.update(copy.deepcopy(value['plan']))
        return value

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value['verdicts']:
            if row['claim_path'] == 'safety_alerts':
                row.update(verdict='REGISTRY_MISMATCH', repairable=repairable, reason_codes=['PARENT_SUPPORT_INVALID'])
        return value

    outcome, provider = run({**candidate_hooks.HOOKS, 'author_grounded_rehabilitation_plan': author,
                             'verify_complete_artifact': verify})
    assert outcome.disposition == 'PROCEED'
    # Each delivered row carries the server's row identity (domain/plan_rows, root 4.1),
    # never authored: the authored content is unchanged.
    from app.features.plan_generation.domain.plan_rows import without_row_identity

    assert without_row_identity(outcome.artifact['plan']['safety_alerts']) == original['safety_alerts']
    # Since 2026-09-29 the bare section statement is support for each item
    # (`safety_alerts.0..2`), never a question of its own: it is not
    # asked, so it cannot be refused, withheld as `repair:NO_SUCH_LEAF`, or
    # reported to the doctor as a withheld path (staging jobs f4525464,
    # d406fb99; 53 jobs carried that reason). The verifier hook above therefore
    # finds no such row, and the children stand untouched.
    assert 'safety_alerts' not in outcome.withheld_paths
    assert 'repair:NO_SUCH_LEAF' not in set(outcome.withheld_reasons.values())
    assert len(provider.calls) == 3, 'A non-content statement must not purchase a useless repair'


@pytest.mark.parametrize('path', ['phases.0.goal', 'phases.0.phase_name', 'plan_metadata.diagnosis_short'])
def test_every_server_enumerated_leaf_can_actually_be_pruned(path):
    plan = candidate_hooks.delivered_plan(['registry-1'])
    original = copy.deepcopy(plan)
    assert path in consequential_plan_leaves(plan)
    result = prune_plan(plan, [path])
    leaf = result
    for part in path.split('.'):
        leaf = leaf[int(part)] if isinstance(leaf, list) else leaf[part]
    assert not leaf, 'A refused clinical leaf survived in the deliverable'
    assert plan == original
    assert result['phases'][0]['exercises'] == original['phases'][0]['exercises']


@pytest.mark.parametrize('path', ['safety_alerts', 'phases.-1.exercises.0',
                                  'phases.0.exercises.99', 'plan_metadata.patient_name', 'unknown'])
def test_destructive_selector_requires_exact_server_authority(path):
    plan = candidate_hooks.delivered_plan(['registry-1'])
    plan['safety_alerts'] = [{'alert': name, 'detail': name} for name in ('First', 'Second', 'Third')]
    with pytest.raises(ValueError, match='server-enumerated'):
        prune_plan(plan, [path])


def test_multiple_list_deletions_use_original_indices():
    plan = {'safety_alerts': [str(i) for i in range(15)], 'reassessment': 'Keep me'}
    result = prune_plan(plan, ['safety_alerts.2', 'safety_alerts.10', 'safety_alerts.12'])
    assert result['safety_alerts'] == [str(i) for i in range(15) if i not in {2, 10, 12}]
    assert result['reassessment'] == 'Keep me'
