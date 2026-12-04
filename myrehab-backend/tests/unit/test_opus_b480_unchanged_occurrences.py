from copy import deepcopy
from app.features.plan_generation.application.media_binding import rebind_positional_metadata
from tests.unit.test_provenance_phase_numbers import bound_fixture, resolved

def test_opus_goal_only_edit_preserves_unchanged_conflicting_registry_occurrences():
    original = bound_fixture()
    original['phases'][1]['exercises'][0].update(name='Movement 0', reps=5)
    original['__meta']['exercise_provenance'][1]['name'] = 'Movement 0'
    edited = deepcopy(original)
    edited['phases'][0]['goal'] = 'Edited goal only'
    rebind_positional_metadata(original, edited)
    assert resolved(edited) == ['EX_0', 'EX_1']
    assert edited['__meta']['safety']['media_bindings'] == original['__meta']['safety']['media_bindings']
    for i in (0,1):
        assert edited['phases'][i]['exercises'][0]['video_url'] == original['phases'][i]['exercises'][0]['video_url']

import pytest

@pytest.mark.parametrize('operation', ['delete_peer', 'copy_peer', 'replace_peer_phase'])
def test_unchanged_phase_cannot_guess_after_peer_occurrence_changes(operation):
    original = bound_fixture()
    original['phases'][1]['exercises'][0].update(name='Movement 0', reps=5)
    original['__meta']['exercise_provenance'][1]['name'] = 'Movement 0'
    edited = deepcopy(original)
    if operation == 'delete_peer':
        edited['phases'].pop()
    elif operation == 'copy_peer':
        copied = deepcopy(edited['phases'][1])
        copied['phase_number'] = 3
        edited['phases'].append(copied)
    else:
        edited['phases'][1]['phase_number'] = 3
    rebind_positional_metadata(original, edited)
    assert resolved(edited) == [''] * len(edited['phases'])
    assert not edited['__meta']['exercise_provenance']
    assert all(row['media_state'] == 'DOCTOR_MAY_ADD' for row in edited['__meta']['safety']['media_bindings'])


def test_phase_order_change_preserves_every_unchanged_numbered_occurrence():
    original = bound_fixture()
    original['phases'][1]['exercises'][0].update(name='Movement 0', reps=5)
    original['__meta']['exercise_provenance'][1]['name'] = 'Movement 0'
    edited = deepcopy(original)
    edited['phases'].reverse()
    rebind_positional_metadata(original, edited)
    assert resolved(edited) == ['EX_1', 'EX_0']
