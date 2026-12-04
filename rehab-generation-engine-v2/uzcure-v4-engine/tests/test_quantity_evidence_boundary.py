from copy import deepcopy

from uzcure_v4 import engine
from uzcure_v4.dose import normalize_rows


def test_one_sided_hold_survives_handoff_without_becoming_exact():
    raw = {'exercise_id': 'BOUNDARY_QUANTITY', 'specialty': 'test', 'dosage_ranges':
           {'sets': 2, 'reps': 8, 'hold_max': 37}}
    row = normalize_rows([raw])[0]
    offered = engine.dose_bounds(row)
    assert 'hold_s' not in offered
    assert offered.get('quantity_limits') == row['dose_v1']['quantity_limits']
    assert offered['quantity_limits']['hold_s']['min'] is None
    assert offered['quantity_limits']['hold_s']['max'] == 37
    assert engine.has_registry_dose(row)


def test_invalid_quantity_reaches_models_verbatim_without_shared_mutation():
    raw = {'exercise_id': 'BOUNDARY_CONFLICT', 'specialty': 'test', 'dosage_ranges':
           {'sets': 2, 'reps_min': 8, 'reps_max': 'not stated'}}
    row = normalize_rows([raw])[0]
    expected = deepcopy(row['dose_v1']['quantity_withheld'])
    offered = engine.dose_bounds(row)
    assert offered.get('quantity_withheld') == expected
    assert not engine.has_registry_dose(row)
    offered['quantity_withheld'].clear()
    assert row['dose_v1']['quantity_withheld'] == expected


def test_conflicting_hold_cannot_be_auto_prescribed_from_other_valid_counts():
    row = normalize_rows([{'exercise_id': 'CONFLICTING_HOLD', 'specialty': 'test',
                           'dosage_ranges': {'sets': 2, 'reps': 8,
                                             'hold_seconds': 45, 'hold_max': 30}}])[0]
    assert row['dose_v1']['quantity_withheld']
    assert not engine.has_registry_dose(row)
