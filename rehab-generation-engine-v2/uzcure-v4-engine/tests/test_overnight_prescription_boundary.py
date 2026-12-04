"""Real source intervals must survive authoring and final delivery boundaries."""
import copy
import json
from pathlib import Path

import pytest

from uzcure_v4 import dose, engine
from uzcure_v4.prescription_authority import authored_dimension_violations

ROWS = {r['exercise_id']: r for r in json.loads((Path(__file__).parent /
    'fixtures/withholding_v9_authority_rows.json').read_text(encoding='utf8'))}


@pytest.mark.parametrize('eid,minimum', [('V1259_VEST_005', 600), ('V1259_W12_VEST_016', 480)])
def test_independent_continuous_interval_reaches_author(eid, minimum):
    row = copy.deepcopy(ROWS[eid])
    row['dose_v1'] = dose.build_dose(row, set())
    scope = engine.dose_bounds(row)['quantity_scope']
    assert scope['kind'] == 'continuous_overnight_interval'
    assert scope['seconds'] == [str(minimum * 60), '43200']


@pytest.mark.parametrize('eid,minimum', [('V1259_VEST_005', 600), ('V1259_W12_VEST_016', 480)])
def test_authored_interval_cannot_be_shortened_or_converted_to_repeated_holds(eid, minimum):
    row = copy.deepcopy(ROWS[eid])
    before = copy.deepcopy(row)
    for duration in (288, 360, 361, minimum - 1, 721, None):
        assert authored_dimension_violations(row, {'duration_minutes': duration})
    for field in ('sets', 'reps', 'hold_seconds'):
        assert authored_dimension_violations(row, {'duration_minutes': minimum, field: 5})
    for duration in (minimum, 600, 720):
        assert not authored_dimension_violations(row, {'duration_minutes': duration})
        assert not authored_dimension_violations(row, {'duration_seconds': str(duration * 60)})
    assert row == before


def test_unknown_component_does_not_gain_an_inferred_overnight_bound():
    row = copy.deepcopy(ROWS['V1259_VEST_005'])
    row['instructions']['en'] = 'Take 5 breaths per cycle.'
    assert not authored_dimension_violations(row, {'reps': 5, 'duration_minutes': 360})


@pytest.mark.parametrize('eid', ['V1259_VEST_005', 'V1259_W12_VEST_016'])
def test_actual_plan_checker_rejects_generated_shortened_interval(eid):
    from types import SimpleNamespace
    from test_engine import CheckRules, REG
    row = copy.deepcopy(ROWS[eid])
    row['dose_v1'] = dose.build_dose(row, set())
    rules = CheckRules()
    context = rules.ctx()
    context['by_need']['N1'][0] = eid
    plan = rules.plan(context)
    for exercise in plan['phases'][0]['exercises']:
        if exercise['exercise_id'] == eid:
            exercise.update(duration_minutes=361, reps=5, sets=1)
    issues, _ = engine.check(plan, context, SimpleNamespace(by_id={**REG.by_id, eid: row}))
    assert any(issue['level'] == 'error' and issue.get('code') == 'REGISTRY_DIMENSION_HOLD'
               for issue in issues)


def test_render_refuses_invalid_interval_but_keeps_corrected_prescription():
    from types import SimpleNamespace
    row = copy.deepcopy(ROWS['V1259_VEST_005'])
    eid = row['exercise_id']
    reg = SimpleNamespace(by_id={eid: row})
    exercise = dict(exercise_id=eid, need_id='N1', note='', side='not_applicable',
                    sets=None, reps=None, hold_seconds=None, duration_minutes=361,
                    sessions_per_day=1, days_per_week=1, intensity=None)
    plan = dict(phases=[dict(name='case', goal='source interval',
                            progression=dict(text='', source_ids=[], unsourced=True), exercises=[exercise])],
                statements=[], doctor_questions=[], needs_disposition=[], uncovered_needs=[])
    assert all(not view['phases'][0]['exercises'] for view in engine.render(plan, reg, 'en').values())
    exercise['duration_minutes'] = 600
    assert all(view['phases'][0]['exercises'] for view in engine.render(plan, reg, 'en').values())
