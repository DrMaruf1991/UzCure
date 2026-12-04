"""Valid clinical items survive domain validation and the public API projection."""
from copy import deepcopy

import pytest
from pydantic import ValidationError

from app.features.plan_generation.domain.entities import GeneratedPlan


def plan_with_exercises(count):
    return {
        'plan_metadata': {
            'patient_name': 'Fixture Person', 'patient_id': '42', 'diagnosis_short': 'Synthetic projection case',
            'start_date': '2026-09-06', 'post_discharge_cap_weeks': 8, 'post_discharge_note': 'Recorded review context',
        },
        'phases': [{
            'phase_number': 1, 'phase_name': 'Recorded phase', 'duration': 'Recorded duration', 'goal': 'Recorded functional goal',
            'exercises': [{
                'name': f'Independently recorded activity {index}', 'instructions': f'Complete instructions {index}',
                'monitoring': f'Patient-specific monitoring {index}', 'precautions': f'Precaution {index}',
                'contraindications': f'Contraindication {index}', 'progression': f'Progression {index}',
                'regression': f'Regression {index}', 'rest_seconds': 60, 'has_video': False,
                'media_state': 'not_required', 'evidence_pmids': ['12345678'],
            } for index in range(count)],
        }],
        'diet_plan': {},
        'actions': {'approve_button': 'Approve', 'edit_button': 'Edit', 'reject_button': 'Reject'},
    }


@pytest.mark.parametrize('count', [1, 7, 15, 30])
def test_every_schema_valid_exercise_and_its_safety_content_reaches_the_api(count):
    source = plan_with_exercises(count)
    original = deepcopy(source)
    api = GeneratedPlan.model_validate(source).to_api_dict()
    assert len(api['phases'][0]['exercises']) == count
    for expected, actual in zip(original['phases'][0]['exercises'], api['phases'][0]['exercises'], strict=True):
        assert {key: actual[key] for key in expected} == expected
    assert source == original, 'Validation must not mutate the caller\'s clinical object'


def test_an_invalid_list_is_rejected_explicitly_instead_of_truncated_into_a_valid_plan():
    with pytest.raises(ValidationError):
        GeneratedPlan.model_validate(plan_with_exercises(31))
